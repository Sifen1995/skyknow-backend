import hashlib
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import text

from app.composition.audit import record_audit_event
from app.composition.identity import (
    TenantContext,
    get_assign_role_permissions_use_case,
    get_complete_onboarding_use_case,
    get_create_identity_provider_use_case,
    get_create_organisation_unit_use_case,
    get_create_unit_type_use_case,
    get_delete_identity_provider_use_case,
    get_delete_organisation_unit_use_case,
    get_exchange_oidc_code_use_case,
    get_handle_oidc_callback_use_case,
    get_initiate_oidc_login_use_case,
    get_list_identity_providers_use_case,
    get_list_organisation_units_use_case,
    get_list_permissions_use_case,
    get_list_public_sso_providers_use_case,
    get_list_roles_use_case,
    get_list_unit_types_use_case,
    get_replace_role_permissions_use_case,
    get_revoke_role_permission_use_case,
    get_role_use_case,
    get_tenant_context,
    get_tenant_login_use_case,
    get_tenant_logout_use_case,
    get_tenant_refresh_use_case,
    get_test_oidc_discovery_use_case,
    get_update_identity_provider_use_case,
    get_update_unit_type_use_case,
)
from app.core.db import set_tenant_search_path
from app.core.security import hash_password
from app.modules.identity.application.auth import (
    CompleteOnboarding,
    TenantLogin,
    TenantLogout,
    TenantRefreshTokenUseCase,
)
from app.modules.identity.application.dtos import (
    CreateIdentityProviderInput,
    CreateOrganisationUnitInput,
    CreateUnitTypeInput,
    CurrentUserContext,
    OIDCSettingsInput,
    TenantLoginRequest,
    TenantLogoutRequest,
    TenantRefreshRequest,
    TenantUserProfile,
    UpdateIdentityProviderInput,
    UpdateUnitTypeInput,
)
from app.modules.identity.application.identity_providers import (
    CreateIdentityProvider,
    DeleteIdentityProvider,
    ExchangeOIDCCode,
    HandleOIDCCallback,
    InitiateOIDCLogin,
    ListIdentityProviders,
    ListPublicSSOProviders,
    OIDCDiscoveryTester,
    UpdateIdentityProvider,
)
from app.modules.identity.application.organisation_units import (
    CreateOrganisationUnit,
    DeleteOrganisationUnit,
    ListOrganisationUnits,
)
from app.modules.identity.application.permissions import Permission
from app.modules.identity.application.roles import (
    AssignRolePermissions,
    GetRole,
    ListPermissions,
    ListRoles,
    ReplaceRolePermissions,
    RevokeRolePermission,
)
from app.modules.identity.application.unit_types import (
    CreateUnitType,
    ListUnitTypes,
    UpdateUnitType,
)
from app.modules.identity.interface.schemas import (
    AcceptInviteRequest,
    AcceptInviteResponse,
    CreateOrganisationUnitRequest,
    CreateUnitTypeRequest,
    DeleteIdPResponse,
    DeleteOrganisationUnitResponse,
    IdPCreate,
    IdPResponse,
    IdPUpdate,
    OIDCExchangeRequestBody,
    OIDCExchangeResponse,
    OIDCTestRequest,
    OIDCTestResponse,
    OnboardingRequestBody,
    OrganisationUnitDetailResponse,
    OrganisationUnitResponse,
    PermissionCatalogResponse,
    PublicSSOProviderResponse,
    RolePermissionsUpdateRequest,
    RoleWithPermissionsResponse,
    TenantLoginRequestBody,
    TenantLoginResponse,
    TenantLogoutRequestBody,
    TenantLogoutResponse,
    TenantRefreshRequestBody,
    TenantRefreshResponse,
    TenantUserProfileResponse,
    UnitTypeResponse,
    UpdateUnitTypeRequest,
    ValidateInviteRequest,
    ValidateInviteResponse,
)
from app.routers.security import (
    AuthenticatedUser,
    require_authenticated_user,
    require_permission,
    require_trusted_origin,
)

router = APIRouter(prefix="/identity", tags=["Identity"])


def _build_user_profile_response(user: TenantUserProfile) -> TenantUserProfileResponse:
    return TenantUserProfileResponse(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        organisation_unit_id=user.organisation_unit_id,
        status=user.status,
        is_admin=user.is_admin,
        permissions=list(user.permissions),
    )


@router.post(
    "/login",
    response_model=TenantLoginResponse,
    summary="User Login",
    description=(
        "Authenticates tenant user or administrator credentials against the active tenant schema. "
        "User role and administrative privileges are resolved from the tenant's roles table via Redis cache. "
        "Tenant context is resolved via the 'X-Tenant-Subdomain' header or request host."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        401: {"description": "Invalid credentials or unapproved account."},
        403: {"description": "User disabled or tenant inactive."},
        404: {"description": "Tenant not found."},
        422: {"description": "Validation error on request payload."},
    },
)
async def login(
    payload: TenantLoginRequestBody,
    http_request: Request,
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[TenantLogin, Depends(get_tenant_login_use_case)],
) -> TenantLoginResponse:
    login_req = TenantLoginRequest(email=str(payload.email), password=payload.password)
    try:
        result = await use_case.execute(login_req, subdomain=ctx.subdomain)
    except Exception as exc:
        await record_audit_event(
            ctx.session,
            request=http_request,
            actor_email=str(payload.email),
            action="auth.login_failed",
            resource_type="user",
            status="failure",
            details={"reason": type(exc).__name__},
            commit=True,
        )
        raise
    await record_audit_event(
        ctx.session,
        request=http_request,
        actor=result.user,
        action="auth.login",
        resource_type="user",
        resource_id=result.user.id,
        organisation_unit_id=result.user.organisation_unit_id,
        status="success",
        commit=True,
    )
    return TenantLoginResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        family_id=result.family_id,
        current_generation=result.current_generation,
        token_type="bearer",
        expires_in=result.expires_in,
        permissions=list(result.user.permissions),
        user=_build_user_profile_response(result.user),
    )


@router.post(
    "/refresh",
    response_model=TenantRefreshResponse,
    summary="Rotate Refresh Token",
    description=(
        "Rotates a tenant user/admin refresh token family. Invalidates prior generation and detects "
        "theft if a revoked or stale generation is presented."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        401: {"description": "Refresh token is invalid, expired, or compromised."},
        403: {"description": "Tenant inactive or user disabled."},
        404: {"description": "Tenant not found."},
        422: {"description": "Validation error on request payload."},
    },
)
async def refresh(
    payload: TenantRefreshRequestBody,
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        TenantRefreshTokenUseCase, Depends(get_tenant_refresh_use_case)
    ],
) -> TenantRefreshResponse:
    request = TenantRefreshRequest(
        family_id=payload.family_id,
        count=payload.count,
        refresh_token=payload.refresh_token,
    )
    result = await use_case.execute(request, subdomain=ctx.subdomain)
    return TenantRefreshResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        family_id=result.family_id,
        current_generation=result.current_generation,
        token_type="bearer",
        expires_in=result.expires_in,
        permissions=list(result.permissions),
    )


@router.post(
    "/logout",
    response_model=TenantLogoutResponse,
    summary="User Logout",
    description="Invalidates the specified refresh token family for the user.",
    responses={
        404: {"description": "Tenant not found."},
        422: {"description": "Validation error on request payload."},
    },
)
async def logout(
    payload: TenantLogoutRequestBody,
    http_request: Request,
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[TenantLogout, Depends(get_tenant_logout_use_case)],
) -> TenantLogoutResponse:
    logout_req = TenantLogoutRequest(family_id=payload.family_id)
    await use_case.execute(logout_req)
    await set_tenant_search_path(ctx.session, ctx.schema_name, is_local=True)
    await record_audit_event(
        ctx.session,
        request=http_request,
        action="auth.logout",
        resource_type="session",
        details={"family_id": str(payload.family_id)},
        commit=True,
    )
    return TenantLogoutResponse()


@router.post(
    "/organisation-units",
    response_model=OrganisationUnitResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Organisation Unit",
    description=(
        "Creates a new organisation unit within the active tenant hierarchy and records an entry "
        "in the tenant audit log. Requires an authenticated tenant user/admin."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        201: {"description": "Organisation unit created successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Unit type or parent organisation unit not found."},
        409: {"description": "Organisation unit path already exists."},
        422: {"description": "Validation error or invalid hierarchy level."},
    },
)
async def create_organisation_unit(
    payload: CreateOrganisationUnitRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        CreateOrganisationUnit, Depends(get_create_organisation_unit_use_case)
    ],
) -> OrganisationUnitResponse:
    dto_input = CreateOrganisationUnitInput(
        name=payload.name,
        unit_type_id=payload.unit_type_id,
        parent_id=payload.parent_id,
        slug=payload.slug,
    )
    result = await use_case.execute(
        dto_input,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return OrganisationUnitResponse.model_validate(result)


@router.post(
    "/organization-units",
    response_model=OrganisationUnitResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def create_organization_unit_alias(
    payload: CreateOrganisationUnitRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        CreateOrganisationUnit, Depends(get_create_organisation_unit_use_case)
    ],
) -> OrganisationUnitResponse:
    return await create_organisation_unit(payload, current_user, ctx, use_case)


unit_types_router = APIRouter(tags=["Organisation Units"])


@unit_types_router.get(
    "/org-unit-types",
    response_model=list[UnitTypeResponse],
    summary="List Organization Unit Types",
    description=(
        "Returns all organizational unit types for the active tenant schema, "
        "including id, name, level, and capabilities. "
        "Requires an authenticated tenant user/admin and 'X-Tenant-Subdomain' header or host-based tenant resolution."
    ),
    responses={
        200: {"description": "List of organizational unit types."},
        401: {"description": "Authentication required or invalid token."},
        404: {"description": "Tenant schema not found."},
    },
)
async def list_org_unit_types(
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[ListUnitTypes, Depends(get_list_unit_types_use_case)],
) -> list[UnitTypeResponse]:
    unit_types = await use_case.execute()
    return [UnitTypeResponse.model_validate(ut) for ut in unit_types]


@unit_types_router.get(
    "/organization-unit-types",
    response_model=list[UnitTypeResponse],
    include_in_schema=False,
)
async def list_organization_unit_types_alias(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[ListUnitTypes, Depends(get_list_unit_types_use_case)],
) -> list[UnitTypeResponse]:
    return await list_org_unit_types(current_user, ctx, use_case)


@router.get(
    "/org-unit-types",
    response_model=list[UnitTypeResponse],
    include_in_schema=False,
)
async def list_org_unit_types_identity_alias(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[ListUnitTypes, Depends(get_list_unit_types_use_case)],
) -> list[UnitTypeResponse]:
    return await list_org_unit_types(current_user, ctx, use_case)


@unit_types_router.post(
    "/org-unit-types",
    response_model=UnitTypeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Organization Unit Type",
    description=(
        "Creates a new organizational unit type in the active tenant schema and logs an entry "
        "in the tenant audit log. Requires an authenticated tenant user/admin."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        201: {"description": "Unit type created successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Tenant schema not found."},
        409: {"description": "Unit type with this name already exists."},
        422: {"description": "Validation error on request payload."},
    },
)
async def create_org_unit_type(
    payload: CreateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[CreateUnitType, Depends(get_create_unit_type_use_case)],
) -> UnitTypeResponse:
    dto_input = CreateUnitTypeInput(
        name=payload.name,
        level=payload.level,
        capabilities=payload.capabilities,
    )
    result = await use_case.execute(
        dto_input,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return UnitTypeResponse.model_validate(result)


@unit_types_router.post(
    "/organization-unit-types",
    response_model=UnitTypeResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def create_organization_unit_types_alias(
    payload: CreateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[CreateUnitType, Depends(get_create_unit_type_use_case)],
) -> UnitTypeResponse:
    return await create_org_unit_type(payload, current_user, ctx, use_case)


@router.post(
    "/org-unit-types",
    response_model=UnitTypeResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def create_org_unit_types_identity_alias(
    payload: CreateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[CreateUnitType, Depends(get_create_unit_type_use_case)],
) -> UnitTypeResponse:
    return await create_org_unit_type(payload, current_user, ctx, use_case)


@unit_types_router.patch(
    "/org-unit-types/{unit_type_id}",
    response_model=UnitTypeResponse,
    summary="Update Organization Unit Type",
    description=(
        "Partially updates an existing organizational unit type in the active tenant schema. "
        "Only provided fields are modified; omitted/null fields remain unchanged. "
        "Records an update entry in the tenant audit log. Requires an authenticated tenant user/admin."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        200: {"description": "Unit type updated successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Unit type not found."},
        409: {"description": "Unit type with this name already exists."},
        422: {"description": "Validation error on request payload."},
    },
)
async def update_org_unit_type(
    unit_type_id: UUID,
    payload: UpdateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[UpdateUnitType, Depends(get_update_unit_type_use_case)],
) -> UnitTypeResponse:
    dto_input = UpdateUnitTypeInput(
        name=payload.name,
        level=payload.level,
        capabilities=payload.capabilities,
    )
    result = await use_case.execute(
        unit_type_id=unit_type_id,
        input_data=dto_input,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return UnitTypeResponse.model_validate(result)


@unit_types_router.put(
    "/org-unit-types/{unit_type_id}",
    response_model=UnitTypeResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def update_org_unit_type_put(
    unit_type_id: UUID,
    payload: UpdateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[UpdateUnitType, Depends(get_update_unit_type_use_case)],
) -> UnitTypeResponse:
    return await update_org_unit_type(
        unit_type_id, payload, current_user, ctx, use_case
    )


@unit_types_router.patch(
    "/organization-unit-types/{unit_type_id}",
    response_model=UnitTypeResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def update_organization_unit_types_alias(
    unit_type_id: UUID,
    payload: UpdateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[UpdateUnitType, Depends(get_update_unit_type_use_case)],
) -> UnitTypeResponse:
    return await update_org_unit_type(
        unit_type_id, payload, current_user, ctx, use_case
    )


@unit_types_router.put(
    "/organization-unit-types/{unit_type_id}",
    response_model=UnitTypeResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def update_organization_unit_types_put_alias(
    unit_type_id: UUID,
    payload: UpdateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[UpdateUnitType, Depends(get_update_unit_type_use_case)],
) -> UnitTypeResponse:
    return await update_org_unit_type(
        unit_type_id, payload, current_user, ctx, use_case
    )


@router.patch(
    "/org-unit-types/{unit_type_id}",
    response_model=UnitTypeResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def update_org_unit_types_identity_alias(
    unit_type_id: UUID,
    payload: UpdateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[UpdateUnitType, Depends(get_update_unit_type_use_case)],
) -> UnitTypeResponse:
    return await update_org_unit_type(
        unit_type_id, payload, current_user, ctx, use_case
    )


@router.put(
    "/org-unit-types/{unit_type_id}",
    response_model=UnitTypeResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def update_org_unit_types_identity_put_alias(
    unit_type_id: UUID,
    payload: UpdateUnitTypeRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[UpdateUnitType, Depends(get_update_unit_type_use_case)],
) -> UnitTypeResponse:
    return await update_org_unit_type(
        unit_type_id, payload, current_user, ctx, use_case
    )


org_units_router = APIRouter(tags=["Organisation Units"])


@org_units_router.get(
    "/org-units",
    response_model=list[OrganisationUnitDetailResponse],
    summary="List Organisation Units",
    description=(
        "Returns all organisation units with their nested unit type details for the active tenant schema. "
        "Requires an authenticated tenant user/admin and 'X-Tenant-Subdomain' header or host-based tenant resolution."
    ),
    responses={
        200: {"description": "List of organisation units with unit type details."},
        401: {"description": "Authentication required or invalid token."},
        404: {"description": "Tenant schema not found."},
    },
)
async def list_org_units(
    _current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ListOrganisationUnits, Depends(get_list_organisation_units_use_case)
    ],
) -> list[OrganisationUnitDetailResponse]:
    units = await use_case.execute()
    return [OrganisationUnitDetailResponse.model_validate(u) for u in units]


@org_units_router.get(
    "/organization-units",
    response_model=list[OrganisationUnitDetailResponse],
    include_in_schema=False,
)
async def list_organization_units_alias(
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ListOrganisationUnits, Depends(get_list_organisation_units_use_case)
    ],
) -> list[OrganisationUnitDetailResponse]:
    return await list_org_units(current_user, ctx, use_case)


@router.get(
    "/org-units",
    response_model=list[OrganisationUnitDetailResponse],
    include_in_schema=False,
)
async def list_org_units_identity_alias(
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ListOrganisationUnits, Depends(get_list_organisation_units_use_case)
    ],
) -> list[OrganisationUnitDetailResponse]:
    return await list_org_units(current_user, ctx, use_case)


@router.get(
    "/organisation-units",
    response_model=list[OrganisationUnitDetailResponse],
    include_in_schema=False,
)
async def list_organisation_units_identity_alias(
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ListOrganisationUnits, Depends(get_list_organisation_units_use_case)
    ],
) -> list[OrganisationUnitDetailResponse]:
    return await list_org_units(current_user, ctx, use_case)


@org_units_router.post(
    "/org-units",
    response_model=OrganisationUnitResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Organisation Unit",
    description=(
        "Creates a new organisation unit within the active tenant hierarchy and records an entry "
        "in the tenant audit log. The slug and path are auto-generated from name and hierarchy if omitted."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        201: {"description": "Organisation unit created successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Unit type or parent organisation unit not found."},
        409: {"description": "Organisation unit path already exists."},
        422: {"description": "Validation error or invalid hierarchy level."},
    },
)
async def create_org_unit(
    payload: CreateOrganisationUnitRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        CreateOrganisationUnit, Depends(get_create_organisation_unit_use_case)
    ],
) -> OrganisationUnitResponse:
    return await create_organisation_unit(payload, current_user, ctx, use_case)


@org_units_router.post(
    "/organization-units",
    response_model=OrganisationUnitResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def create_organization_units_top_alias(
    payload: CreateOrganisationUnitRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        CreateOrganisationUnit, Depends(get_create_organisation_unit_use_case)
    ],
) -> OrganisationUnitResponse:
    return await create_organisation_unit(payload, current_user, ctx, use_case)


@router.post(
    "/org-units",
    response_model=OrganisationUnitResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def create_org_units_identity_alias(
    payload: CreateOrganisationUnitRequest,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        CreateOrganisationUnit, Depends(get_create_organisation_unit_use_case)
    ],
) -> OrganisationUnitResponse:
    return await create_organisation_unit(payload, current_user, ctx, use_case)


@org_units_router.delete(
    "/org-units/{unit_id}",
    response_model=DeleteOrganisationUnitResponse,
    summary="Delete Organisation Unit",
    description=(
        "Deletes an organisation unit and its attached unit type from the active tenant schema. "
        "Records deletion entries in the tenant audit log. Requires an authenticated tenant user/admin."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        200: {
            "description": "Organisation unit and attached unit type deleted successfully."
        },
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Organisation unit not found."},
        409: {
            "description": "Organisation unit has children, users, or attached unit type in use."
        },
    },
)
async def delete_org_unit(
    unit_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteOrganisationUnit, Depends(get_delete_organisation_unit_use_case)
    ],
) -> DeleteOrganisationUnitResponse:
    result = await use_case.execute(
        unit_id=unit_id,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return DeleteOrganisationUnitResponse(
        id=result.id,
        name=result.name,
        deleted_unit_type_id=result.deleted_unit_type_id,
        message=result.message,
    )


@org_units_router.delete(
    "/organization-units/{unit_id}",
    response_model=DeleteOrganisationUnitResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def delete_organization_units_top_alias(
    unit_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteOrganisationUnit, Depends(get_delete_organisation_unit_use_case)
    ],
) -> DeleteOrganisationUnitResponse:
    return await delete_org_unit(unit_id, current_user, ctx, use_case)


@router.delete(
    "/org-units/{unit_id}",
    response_model=DeleteOrganisationUnitResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def delete_org_units_identity_alias(
    unit_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteOrganisationUnit, Depends(get_delete_organisation_unit_use_case)
    ],
) -> DeleteOrganisationUnitResponse:
    return await delete_org_unit(unit_id, current_user, ctx, use_case)


@router.delete(
    "/organisation-units/{unit_id}",
    response_model=DeleteOrganisationUnitResponse,
    include_in_schema=False,
    dependencies=[Depends(require_trusted_origin)],
)
async def delete_organisation_units_identity_alias(
    unit_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ORG_UNIT_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteOrganisationUnit, Depends(get_delete_organisation_unit_use_case)
    ],
) -> DeleteOrganisationUnitResponse:
    return await delete_org_unit(unit_id, current_user, ctx, use_case)


admin_idp_router = APIRouter(
    prefix="/admin/identity-providers",
    tags=["Admin Identity Providers"],
)


@admin_idp_router.get(
    "",
    response_model=list[IdPResponse],
    summary="List Identity Providers",
    description=(
        "Lists all configured identity providers in the active tenant schema. "
        "Any stored client secrets are masked and exposed only via `has_client_secret`."
    ),
    responses={
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Tenant inactive."},
        404: {"description": "Tenant schema not found."},
    },
)
async def list_identity_providers(
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ListIdentityProviders, Depends(get_list_identity_providers_use_case)
    ],
) -> list[IdPResponse]:
    providers = await use_case.execute()
    return [IdPResponse.model_validate(provider) for provider in providers]


@admin_idp_router.post(
    "",
    response_model=IdPResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Identity Provider",
    description=(
        "Creates a new OIDC identity provider in the active tenant schema. "
        "Any provided `client_secret` is encrypted before storage and masked in the response."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        201: {"description": "Identity provider created successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Tenant schema not found."},
        409: {"description": "An identity provider with this name already exists."},
        422: {"description": "Validation error on request payload."},
    },
)
async def create_identity_provider(
    payload: IdPCreate,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        CreateIdentityProvider, Depends(get_create_identity_provider_use_case)
    ],
) -> IdPResponse:
    dto_input = CreateIdentityProviderInput(
        name=payload.name,
        type=payload.type,
        settings=OIDCSettingsInput(
            issuer_url=str(payload.settings.issuer_url),
            client_id=payload.settings.client_id,
            client_secret=payload.settings.client_secret,
            scopes=payload.settings.scopes,
            groups_claim=payload.settings.groups_claim,
        ),
        auto_login_enabled=payload.auto_login_enabled,
        is_active=payload.is_active,
        enforce_sso=payload.enforce_sso,
    )
    created = await use_case.execute(
        dto_input,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return IdPResponse.model_validate(created)


@admin_idp_router.post(
    "/test-oidc",
    response_model=OIDCTestResponse,
    summary="Test OIDC Discovery",
    description=(
        "Fetches `/.well-known/openid-configuration` from the provided issuer URL "
        "and verifies that required OIDC endpoints (`authorization_endpoint`, `token_endpoint`, `jwks_uri`) are present."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        200: {"description": "OIDC discovery test result."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Tenant schema not found."},
        422: {"description": "Validation error on issuer URL."},
    },
)
async def test_oidc_discovery(
    payload: OIDCTestRequest,
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[OIDCDiscoveryTester, Depends(get_test_oidc_discovery_use_case)],
) -> OIDCTestResponse:
    result = await use_case.test_oidc_discovery(str(payload.issuer_url))
    return OIDCTestResponse.model_validate(result)


@admin_idp_router.patch(
    "/{idp_id}",
    response_model=IdPResponse,
    summary="Update Identity Provider",
    description=(
        "Partially updates an identity provider configuration. "
        "If `settings.client_secret` is omitted or null, the existing encrypted secret is preserved."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        200: {"description": "Identity provider updated successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Identity provider or tenant schema not found."},
        409: {"description": "An identity provider with this name already exists."},
        422: {"description": "Validation error on request payload."},
    },
)
async def update_identity_provider(
    idp_id: UUID,
    payload: IdPUpdate,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        UpdateIdentityProvider, Depends(get_update_identity_provider_use_case)
    ],
) -> IdPResponse:
    settings_input = (
        OIDCSettingsInput(
            issuer_url=str(payload.settings.issuer_url),
            client_id=payload.settings.client_id,
            client_secret=payload.settings.client_secret,
            scopes=payload.settings.scopes,
            groups_claim=payload.settings.groups_claim,
        )
        if payload.settings is not None
        else None
    )
    dto_input = UpdateIdentityProviderInput(
        name=payload.name,
        settings=settings_input,
        auto_login_enabled=payload.auto_login_enabled,
        is_active=payload.is_active,
        enforce_sso=payload.enforce_sso,
    )
    updated = await use_case.execute(
        idp_id,
        dto_input,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return IdPResponse.model_validate(updated)


@admin_idp_router.delete(
    "/{idp_id}",
    response_model=DeleteIdPResponse,
    summary="Delete Identity Provider",
    description="Deletes a configured identity provider from the active tenant schema.",
    dependencies=[Depends(require_trusted_origin)],
    responses={
        200: {"description": "Identity provider deleted successfully."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Untrusted request origin or tenant inactive."},
        404: {"description": "Identity provider or tenant schema not found."},
        409: {
            "description": "Identity provider is in use by existing user identities."
        },
        422: {"description": "Built-in standalone provider cannot be deleted."},
    },
)
async def delete_identity_provider(
    idp_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteIdentityProvider, Depends(get_delete_identity_provider_use_case)
    ],
) -> DeleteIdPResponse:
    result = await use_case.execute(
        idp_id,
        actor_admin_id=UUID(str(current_user.user_id)),
    )
    return DeleteIdPResponse.model_validate(result)


auth_sso_router = APIRouter(
    prefix="/auth",
    tags=["Auth SSO"],
)


@auth_sso_router.get(
    "/sso-providers",
    response_model=list[PublicSSOProviderResponse],
    summary="List Public SSO Providers",
    description=(
        "Looks up active identity providers in the active tenant schema and returns "
        "only public metadata (`id`, `name`, `type`, `auto_login_enabled`, `enforce_sso`)."
    ),
    responses={
        200: {"description": "Active identity providers."},
        403: {"description": "Tenant inactive."},
        404: {"description": "Tenant not found."},
    },
)
async def list_public_sso_providers(
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ListPublicSSOProviders, Depends(get_list_public_sso_providers_use_case)
    ],
) -> list[PublicSSOProviderResponse]:
    providers = await use_case.execute()
    return [PublicSSOProviderResponse.model_validate(p) for p in providers]


@auth_sso_router.get(
    "/oidc/login/{idp_id}",
    status_code=status.HTTP_302_FOUND,
    summary="Initiate OIDC Login",
    description=(
        "Loads the active OIDC identity provider for the tenant, fetches its authorization_endpoint "
        "via OIDC discovery, generates CSRF state & replay-protection nonce, stores them in Redis, "
        "and returns a 302 Redirect to the IdP's authorization endpoint."
    ),
    responses={
        302: {"description": "Redirect to Identity Provider authorization endpoint."},
        403: {"description": "Tenant inactive."},
        404: {"description": "Tenant or active identity provider not found."},
        422: {"description": "Provider is not OIDC or discovery failed."},
    },
)
async def initiate_oidc_login(
    idp_id: UUID,
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[InitiateOIDCLogin, Depends(get_initiate_oidc_login_use_case)],
) -> RedirectResponse:
    redirect_url = await use_case.execute(idp_id=idp_id, tenant_slug=ctx.subdomain)
    return RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)


@auth_sso_router.get(
    "/oidc/callback",
    status_code=status.HTTP_302_FOUND,
    summary="OIDC Authorization Code Callback",
    description=(
        "Consumes the one-time Redis state, activates the tenant schema from trusted state, "
        "exchanges the authorization code for tokens, verifies the ID token signature & claims (RS256/ES256), "
        "JIT-provisions/links the user, stores a 60s one-time exchange code in Redis, and redirects to the frontend."
    ),
    responses={
        302: {
            "description": "Redirect to frontend SSO callback with one-time exchange code."
        },
        401: {
            "description": "Invalid/expired state, token exchange failure, or ID token verification failure."
        },
        403: {"description": "Tenant inactive or user account disabled."},
        404: {"description": "Tenant or active identity provider not found."},
        422: {
            "description": "Missing code/state query parameters or invalid IdP configuration."
        },
    },
)
async def oidc_callback(
    code: Annotated[str, Query(min_length=1)],
    state: Annotated[str, Query(min_length=1)],
    use_case: Annotated[HandleOIDCCallback, Depends(get_handle_oidc_callback_use_case)],
) -> RedirectResponse:
    redirect_url = await use_case.execute(code=code, state=state)
    return RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)


@auth_sso_router.post(
    "/oidc/exchange",
    response_model=OIDCExchangeResponse,
    summary="Exchange OIDC One-Time Code",
    description=(
        "Atomically consumes a one-time OIDC exchange code from Redis, activates the tenant schema, "
        "and issues SkyKnow access & refresh tokens matching standalone login plus onboarding_required."
    ),
    responses={
        200: {"description": "Session tokens issued."},
        400: {"description": "Exchange code is invalid or expired."},
        403: {"description": "Tenant inactive or user account disabled."},
        404: {"description": "Tenant not found."},
        422: {"description": "Validation error on request payload."},
    },
)
async def oidc_exchange(
    payload: OIDCExchangeRequestBody,
    use_case: Annotated[ExchangeOIDCCode, Depends(get_exchange_oidc_code_use_case)],
) -> OIDCExchangeResponse:
    result = await use_case.execute(code=payload.code)
    login_result = result.login_result
    return OIDCExchangeResponse(
        access_token=login_result.access_token,
        refresh_token=login_result.refresh_token,
        family_id=login_result.family_id,
        current_generation=login_result.current_generation,
        token_type="bearer",
        expires_in=login_result.expires_in,
        permissions=list(login_result.user.permissions),
        user=_build_user_profile_response(login_result.user),
        onboarding_required=result.onboarding_required,
    )


@auth_sso_router.post(
    "/onboarding",
    response_model=OIDCExchangeResponse,
    summary="Complete User Onboarding",
    description=(
        "Assigns the authenticated user's organisation unit during first-time SSO onboarding, "
        "marks onboarding_required as false, and returns freshly minted session tokens."
    ),
    responses={
        200: {"description": "Onboarding completed and fresh session tokens issued."},
        401: {"description": "Authentication required or invalid token."},
        403: {"description": "Onboarding already completed or user/tenant disabled."},
        404: {"description": "Organisation unit or tenant not found."},
        422: {"description": "Validation error on request payload."},
    },
)
async def complete_onboarding(
    payload: OnboardingRequestBody,
    http_request: Request,
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[CompleteOnboarding, Depends(get_complete_onboarding_use_case)],
) -> OIDCExchangeResponse:
    login_result = await use_case.execute(
        user_id=UUID(current_user.user_id),
        organisation_unit_id=payload.organisation_unit_id,
        subdomain=ctx.subdomain,
    )
    await record_audit_event(
        ctx.session,
        request=http_request,
        actor=login_result.user,
        action="user.onboarding_completed",
        resource_type="user",
        resource_id=login_result.user.id,
        organisation_unit_id=payload.organisation_unit_id,
        status="success",
        commit=True,
    )
    return OIDCExchangeResponse(
        access_token=login_result.access_token,
        refresh_token=login_result.refresh_token,
        family_id=login_result.family_id,
        current_generation=login_result.current_generation,
        token_type="bearer",
        expires_in=login_result.expires_in,
        permissions=list(login_result.user.permissions),
        user=_build_user_profile_response(login_result.user),
        onboarding_required=False,
    )


@auth_sso_router.post(
    "/validate-invite",
    response_model=ValidateInviteResponse,
    summary="Validate Tenant Admin Invitation Token",
    description=(
        "Checks whether an invitation token is valid, unused, unrevoked, and unexpired. "
        "Uses a POST body so tokens are never recorded in URL access logs."
    ),
    responses={
        200: {"description": "Invitation token is valid."},
        400: {
            "description": "Invitation token is invalid, expired, revoked, or already used."
        },
        404: {"description": "Tenant not found."},
    },
)
async def validate_invite(
    payload: ValidateInviteRequest,
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ValidateInviteResponse:
    token_hash = hashlib.sha256(payload.token.encode()).hexdigest()
    row = (
        await ctx.session.execute(
            text(
                """
                SELECT ui.expires_at, u.email::text AS email, u.name
                FROM user_invitations ui
                JOIN users u ON u.id = ui.user_id
                WHERE ui.token_hash = :token_hash
                  AND ui.used_at IS NULL
                  AND ui.revoked_at IS NULL
                  AND ui.expires_at > now()
                LIMIT 1
                """
            ),
            {"token_hash": token_hash},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation token is invalid, expired, revoked, or already used.",
        )
    return ValidateInviteResponse(
        valid=True,
        email=str(row.email),
        full_name=str(row.name),
        expires_at=row.expires_at,
    )


@auth_sso_router.post(
    "/accept-invite",
    response_model=AcceptInviteResponse,
    summary="Accept Invitation & Set Initial Password",
    description=(
        "Validates the single-use invitation token, sets the admin's password "
        "(min 12 chars), activates the account, and marks the token as used in one transaction."
    ),
    responses={
        200: {"description": "Account activated successfully."},
        400: {
            "description": "Invitation token is invalid, expired, revoked, or already used."
        },
        404: {"description": "Tenant not found."},
        422: {"description": "Password validation failed."},
    },
)
async def accept_invite(
    payload: AcceptInviteRequest,
    http_request: Request,
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> AcceptInviteResponse:
    token_hash = hashlib.sha256(payload.token.encode()).hexdigest()
    row = (
        await ctx.session.execute(
            text(
                """
                SELECT ui.id AS invite_id, ui.user_id, u.email::text AS email,
                       u.organisation_unit_id
                FROM user_invitations ui
                JOIN users u ON u.id = ui.user_id
                WHERE ui.token_hash = :token_hash
                  AND ui.used_at IS NULL
                  AND ui.revoked_at IS NULL
                  AND ui.expires_at > now()
                LIMIT 1
                """
            ),
            {"token_hash": token_hash},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation token is invalid, expired, revoked, or already used.",
        )

    user_id = row.user_id if isinstance(row.user_id, UUID) else UUID(str(row.user_id))
    invite_id = (
        row.invite_id if isinstance(row.invite_id, UUID) else UUID(str(row.invite_id))
    )
    user_email = str(row.email)
    org_unit_id = (
        row.organisation_unit_id
        if isinstance(row.organisation_unit_id, UUID)
        else UUID(str(row.organisation_unit_id))
        if row.organisation_unit_id is not None
        else None
    )

    await ctx.session.execute(
        text(
            """
            INSERT INTO identity_providers (
                id, name, type, auto_login_enabled, is_active
            )
            VALUES (
                :id, 'Local Authentication', 'standalone', false, true
            )
            ON CONFLICT (name) DO NOTHING
            """
        ),
        {"id": uuid4()},
    )
    idp_id = (
        await ctx.session.execute(
            text(
                "SELECT id FROM identity_providers WHERE name = 'Local Authentication'"
            )
        )
    ).scalar_one()

    await ctx.session.execute(
        text(
            """
            INSERT INTO user_identities (
                id, user_id, identity_provider_id, provider_user_id, password_hash
            )
            VALUES (
                :id, :user_id, :idp_id, :provider_user_id, :password_hash
            )
            ON CONFLICT (identity_provider_id, provider_user_id) DO UPDATE SET
                password_hash = EXCLUDED.password_hash
            """
        ),
        {
            "id": uuid4(),
            "user_id": user_id,
            "idp_id": idp_id,
            "provider_user_id": user_email,
            "password_hash": hash_password(payload.password),
        },
    )
    await ctx.session.execute(
        text(
            """
            UPDATE users
            SET status = 'active', updated_at = now()
            WHERE id = :user_id
            """
        ),
        {"user_id": user_id},
    )
    await ctx.session.execute(
        text(
            """
            UPDATE user_invitations
            SET used_at = now()
            WHERE id = :invite_id
            """
        ),
        {"invite_id": invite_id},
    )
    await record_audit_event(
        ctx.session,
        request=http_request,
        actor_email=user_email,
        action="user.invite_accepted",
        resource_type="user",
        resource_id=user_id,
        organisation_unit_id=org_unit_id,
        status="success",
        commit=False,
    )
    await ctx.session.commit()
    return AcceptInviteResponse(
        activated=True,
        email=user_email,
        message="Account activated successfully.",
    )


roles_router = APIRouter(tags=["Roles & Permissions"])


@roles_router.get(
    "/permissions",
    response_model=list[PermissionCatalogResponse],
    summary="List Master Permissions Catalog",
    description="Returns all available permissions from public.permissions.",
)
async def list_permissions(
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[ListPermissions, Depends(get_list_permissions_use_case)],
) -> list[PermissionCatalogResponse]:
    items = await use_case.execute()
    return [PermissionCatalogResponse.model_validate(i) for i in items]


@roles_router.get(
    "/roles",
    response_model=list[RoleWithPermissionsResponse],
    summary="List Roles with Permissions",
    description="Returns all roles in the active tenant schema along with their assigned permissions.",
)
async def list_roles(
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[ListRoles, Depends(get_list_roles_use_case)],
) -> list[RoleWithPermissionsResponse]:
    roles = await use_case.execute()
    return [RoleWithPermissionsResponse.model_validate(r) for r in roles]


@roles_router.get(
    "/roles/{role_id}",
    response_model=RoleWithPermissionsResponse,
    summary="Get Role with Permissions",
    description="Returns a single role in the active tenant schema along with its assigned permissions.",
)
async def get_role(
    role_id: UUID,
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[GetRole, Depends(get_role_use_case)],
) -> RoleWithPermissionsResponse:
    role = await use_case.execute(role_id)
    return RoleWithPermissionsResponse.model_validate(role)


@roles_router.post(
    "/roles/{role_id}/permissions",
    response_model=RoleWithPermissionsResponse,
    summary="Assign Permissions to Role",
    dependencies=[Depends(require_trusted_origin)],
)
async def assign_role_permissions(
    role_id: UUID,
    payload: RolePermissionsUpdateRequest,
    http_request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        AssignRolePermissions, Depends(get_assign_role_permissions_use_case)
    ],
) -> RoleWithPermissionsResponse:
    role = await use_case.execute(role_id, payload.permission_codes)
    await record_audit_event(
        ctx.session,
        request=http_request,
        actor=current_user,
        action="role.permissions_assigned",
        resource_type="role",
        resource_id=role_id,
        details={"permission_codes": sorted(payload.permission_codes)},
        commit=True,
    )
    return RoleWithPermissionsResponse.model_validate(role)


@roles_router.delete(
    "/roles/{role_id}/permissions/{permission_code}",
    response_model=RoleWithPermissionsResponse,
    summary="Revoke Permission from Role",
    dependencies=[Depends(require_trusted_origin)],
)
async def revoke_role_permission(
    role_id: UUID,
    permission_code: str,
    http_request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        RevokeRolePermission, Depends(get_revoke_role_permission_use_case)
    ],
) -> RoleWithPermissionsResponse:
    role = await use_case.execute(role_id, permission_code)
    await record_audit_event(
        ctx.session,
        request=http_request,
        actor=current_user,
        action="role.permission_revoked",
        resource_type="role",
        resource_id=role_id,
        details={"permission_code": permission_code},
        commit=True,
    )
    return RoleWithPermissionsResponse.model_validate(role)


@roles_router.put(
    "/roles/{role_id}/permissions",
    response_model=RoleWithPermissionsResponse,
    summary="Replace Role Permissions",
    dependencies=[Depends(require_trusted_origin)],
)
async def replace_role_permissions(
    role_id: UUID,
    payload: RolePermissionsUpdateRequest,
    http_request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        ReplaceRolePermissions, Depends(get_replace_role_permissions_use_case)
    ],
) -> RoleWithPermissionsResponse:
    role = await use_case.execute(role_id, payload.permission_codes)
    await record_audit_event(
        ctx.session,
        request=http_request,
        actor=current_user,
        action="role.permissions_replaced",
        resource_type="role",
        resource_id=role_id,
        details={"permission_codes": sorted(payload.permission_codes)},
        commit=True,
    )
    return RoleWithPermissionsResponse.model_validate(role)
