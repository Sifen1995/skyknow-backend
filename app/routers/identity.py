from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.composition.identity import (
    TenantContext,
    get_create_organisation_unit_use_case,
    get_create_unit_type_use_case,
    get_delete_organisation_unit_use_case,
    get_list_organisation_units_use_case,
    get_list_unit_types_use_case,
    get_tenant_context,
    get_tenant_login_use_case,
    get_tenant_logout_use_case,
    get_tenant_refresh_use_case,
    get_update_unit_type_use_case,
)
from app.modules.identity.application.create_organisation_unit import (
    CreateOrganisationUnit,
)
from app.modules.identity.application.create_unit_type import CreateUnitType
from app.modules.identity.application.delete_organisation_unit import (
    DeleteOrganisationUnit,
)
from app.modules.identity.application.dtos import (
    CreateOrganisationUnitInput,
    CreateUnitTypeInput,
    TenantLoginRequest,
    TenantLogoutRequest,
    TenantRefreshRequest,
    UpdateUnitTypeInput,
)
from app.modules.identity.application.list_organisation_units import (
    ListOrganisationUnits,
)
from app.modules.identity.application.list_unit_types import ListUnitTypes
from app.modules.identity.application.logout import TenantLogout
from app.modules.identity.application.refresh_token import TenantRefreshTokenUseCase
from app.modules.identity.application.tenant_admin_login import TenantLogin
from app.modules.identity.application.update_unit_type import UpdateUnitType
from app.modules.identity.interface.schemas import (
    CreateOrganisationUnitRequest,
    CreateUnitTypeRequest,
    DeleteOrganisationUnitResponse,
    OrganisationUnitDetailResponse,
    OrganisationUnitResponse,
    TenantLoginRequestBody,
    TenantLoginResponse,
    TenantLogoutRequestBody,
    TenantLogoutResponse,
    TenantRefreshRequestBody,
    TenantRefreshResponse,
    TenantUserProfileResponse,
    UnitTypeResponse,
    UpdateUnitTypeRequest,
)
from app.routers.security import (
    AuthenticatedUser,
    require_authenticated_user,
    require_trusted_origin,
)

router = APIRouter(prefix="/identity", tags=["Identity"])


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
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[TenantLogin, Depends(get_tenant_login_use_case)],
) -> TenantLoginResponse:
    request = TenantLoginRequest(email=str(payload.email), password=payload.password)
    result = await use_case.execute(request, subdomain=ctx.subdomain)
    return TenantLoginResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        family_id=result.family_id,
        current_generation=result.current_generation,
        token_type="bearer",
        expires_in=result.expires_in,
        user=TenantUserProfileResponse(
            id=result.user.id,
            name=result.user.name,
            email=result.user.email,
            role=result.user.role,
            organisation_unit_id=result.user.organisation_unit_id,
            status=result.user.status,
            is_admin=result.user.is_admin,
        ),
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
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[TenantLogout, Depends(get_tenant_logout_use_case)],
) -> TenantLogoutResponse:
    request = TenantLogoutRequest(family_id=payload.family_id)
    await use_case.execute(request)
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
        actor_admin_id=UUID(current_user.user_id),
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    _current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
        actor_admin_id=UUID(current_user.user_id),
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
        actor_admin_id=UUID(current_user.user_id),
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    _ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteOrganisationUnit, Depends(get_delete_organisation_unit_use_case)
    ],
) -> DeleteOrganisationUnitResponse:
    result = await use_case.execute(
        unit_id=unit_id,
        actor_admin_id=UUID(current_user.user_id),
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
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
    current_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[
        DeleteOrganisationUnit, Depends(get_delete_organisation_unit_use_case)
    ],
) -> DeleteOrganisationUnitResponse:
    return await delete_org_unit(unit_id, current_user, ctx, use_case)
