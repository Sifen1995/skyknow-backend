from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.composition.database import get_db
from app.composition.redis import get_redis
from app.config import settings
from app.core.crypto import resolve_fernet_key
from app.core.db import set_tenant_search_path
from app.core.rbac import build_require_permission
from app.core.security import decode_access_token
from app.modules.identity.application.auth import (
    CompleteOnboarding,
    GetCurrentUser,
    TenantLogin,
    TenantLogout,
    TenantRefreshTokenUseCase,
)
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.application.errors import (
    TenantInactiveError,
    TenantNotFoundError,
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
from app.modules.identity.infrastructure.auth import (
    CachedTenantRoleRepository,
    SqlAlchemyRolePermissionRepository,
    SqlAlchemyTenantIdentityRepository,
    SqlAlchemyTenantRefreshTokenRepository,
    SqlAlchemyTenantUserRepository,
)
from app.modules.identity.infrastructure.identity_providers import (
    HttpxOIDCDiscoveryClient,
    HttpxOIDCTokenClient,
    PyJWTOIDCIdTokenVerifier,
    RedisOIDCExchangeStore,
    RedisOIDCStateStore,
    SqlAlchemyOIDCProvisioningRepository,
    SqlAlchemyTenantIdPRepository,
    SqlAlchemyTenantSchemaSwitcher,
)
from app.modules.identity.infrastructure.organisation_units import (
    SqlAlchemyTenantAuditLogRepository,
    SqlAlchemyTenantOrganisationUnitRepository,
)
from app.modules.tenants.domain.enums import TenantStatus
from app.modules.tenants.infrastructure.provisioning import generate_schema_name
from app.modules.tenants.infrastructure.tenants import SqlAlchemyTenantRepository


@dataclass(frozen=True)
class TenantContext:
    subdomain: str
    schema_name: str
    session: AsyncSession


def extract_tenant_identifier(
    request: Request,
    explicit_header: str | None = None,
) -> str:
    """Extract tenant subdomain or custom domain from request headers or host."""
    if explicit_header and explicit_header.strip():
        return explicit_header.strip().lower()

    header_val = (
        request.headers.get("x-tenant-subdomain")
        or request.headers.get("x-tenant")
        or ""
    ).strip()
    if header_val:
        return header_val.lower()

    raw_host = (
        request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    ).strip()
    if not raw_host:
        raise TenantNotFoundError(
            "Missing tenant identification. Please provide the 'X-Tenant-Subdomain' header or access via a tenant host."
        )

    hostname = raw_host.split(":")[0].strip().lower()
    if hostname in ("localhost", "127.0.0.1", "0.0.0.0"):
        raise TenantNotFoundError(
            "Cannot resolve tenant from root host. Please provide 'X-Tenant-Subdomain' header or use a tenant subdomain (e.g. cbe.localhost)."
        )

    parts = hostname.split(".")
    # e.g. "cbe.localhost"
    if len(parts) == 2 and parts[-1] == "localhost":
        return parts[0]

    # e.g. "cbe.skyknow.com"
    if len(parts) >= 3 and parts[0] not in ("www", "api", "app"):
        return parts[0]

    # Custom domain fallback (e.g. "portal.cbe.et")
    return hostname


async def get_tenant_context(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
    x_tenant_subdomain: Annotated[
        str | None,
        Header(
            alias="X-Tenant-Subdomain",
            description="Tenant subdomain (e.g. 'cbe', 'ethiotelecom') or custom domain",
            examples=["cbe"],
        ),
    ] = None,
) -> TenantContext:
    """Resolve tenant from request, verify existence and active status, and set search_path."""
    identifier = extract_tenant_identifier(request, x_tenant_subdomain)
    tenant_repo = SqlAlchemyTenantRepository(session)
    tenant = await tenant_repo.get_by_subdomain_or_custom_domain(identifier)
    if tenant is None:
        raise TenantNotFoundError(f"Tenant '{identifier}' not found")
    if tenant.status != TenantStatus.ACTIVE:
        raise TenantInactiveError(f"Tenant '{tenant.subdomain}' is not active")

    schema_name = generate_schema_name(tenant.subdomain)
    await set_tenant_search_path(session, schema_name)

    return TenantContext(
        subdomain=tenant.subdomain,
        schema_name=schema_name,
        session=session,
    )


def get_tenant_login_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> TenantLogin:
    role_repo = CachedTenantRoleRepository(ctx.session, redis)
    return TenantLogin(
        user_repository=SqlAlchemyTenantUserRepository(ctx.session),
        identity_repository=SqlAlchemyTenantIdentityRepository(ctx.session),
        refresh_token_repository=SqlAlchemyTenantRefreshTokenRepository(ctx.session),
        access_token_ttl_seconds=settings.ACCESS_TOKEN_TTL_SECONDS,
        refresh_token_ttl_seconds=settings.REFRESH_TOKEN_TTL_SECONDS,
        jwt_secret_key=settings.SECRET_KEY.get_secret_value(),
        jwt_algorithm=settings.ALGORITHM,
        role_repository=role_repo,
    )


# Backwards compatibility alias
get_tenant_admin_login_use_case = get_tenant_login_use_case


def get_tenant_refresh_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> TenantRefreshTokenUseCase:
    return TenantRefreshTokenUseCase(
        user_repository=SqlAlchemyTenantUserRepository(ctx.session),
        refresh_token_repository=SqlAlchemyTenantRefreshTokenRepository(ctx.session),
        access_token_ttl_seconds=settings.ACCESS_TOKEN_TTL_SECONDS,
        refresh_token_ttl_seconds=settings.REFRESH_TOKEN_TTL_SECONDS,
        jwt_secret_key=settings.SECRET_KEY.get_secret_value(),
        jwt_algorithm=settings.ALGORITHM,
        role_repository=CachedTenantRoleRepository(ctx.session, redis),
    )


def get_tenant_logout_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> TenantLogout:
    return TenantLogout(
        refresh_token_repository=SqlAlchemyTenantRefreshTokenRepository(ctx.session),
    )


def get_create_organisation_unit_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> CreateOrganisationUnit:
    return CreateOrganisationUnit(
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
    )


def get_delete_organisation_unit_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> DeleteOrganisationUnit:
    return DeleteOrganisationUnit(
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
    )


def get_list_unit_types_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListUnitTypes:
    return ListUnitTypes(
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
    )


def get_create_unit_type_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> CreateUnitType:
    return CreateUnitType(
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
    )


def get_update_unit_type_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> UpdateUnitType:
    return UpdateUnitType(
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
    )


def get_list_organisation_units_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListOrganisationUnits:
    return ListOrganisationUnits(
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
    )


def get_list_identity_providers_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListIdentityProviders:
    return ListIdentityProviders(
        idp_repo=SqlAlchemyTenantIdPRepository(ctx.session),
    )


def _resolve_idp_encryption_key() -> bytes:
    idp_key = (
        settings.IDP_ENCRYPTION_KEY.get_secret_value()
        if settings.IDP_ENCRYPTION_KEY is not None
        else None
    )
    return resolve_fernet_key(
        idp_key,
        fallback_secret=settings.SECRET_KEY.get_secret_value(),
    )


def get_create_identity_provider_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> CreateIdentityProvider:
    return CreateIdentityProvider(
        idp_repo=SqlAlchemyTenantIdPRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
        encryption_key=_resolve_idp_encryption_key(),
    )


def get_update_identity_provider_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> UpdateIdentityProvider:
    return UpdateIdentityProvider(
        idp_repo=SqlAlchemyTenantIdPRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
        encryption_key=_resolve_idp_encryption_key(),
    )


def get_delete_identity_provider_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> DeleteIdentityProvider:
    return DeleteIdentityProvider(
        idp_repo=SqlAlchemyTenantIdPRepository(ctx.session),
        audit_repository=SqlAlchemyTenantAuditLogRepository(ctx.session),
    )


def get_test_oidc_discovery_use_case() -> OIDCDiscoveryTester:
    return OIDCDiscoveryTester(discovery_client=HttpxOIDCDiscoveryClient())


def get_list_public_sso_providers_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListPublicSSOProviders:
    return ListPublicSSOProviders(
        idp_repo=SqlAlchemyTenantIdPRepository(ctx.session),
    )


def get_initiate_oidc_login_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> InitiateOIDCLogin:
    return InitiateOIDCLogin(
        idp_repo=SqlAlchemyTenantIdPRepository(ctx.session),
        discovery_client=HttpxOIDCDiscoveryClient(),
        state_store=RedisOIDCStateStore(redis),
        redirect_uri=settings.OIDC_REDIRECT_URI,
    )


def get_handle_oidc_callback_use_case(
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> HandleOIDCCallback:
    return HandleOIDCCallback(
        state_store=RedisOIDCStateStore(redis),
        schema_switcher=SqlAlchemyTenantSchemaSwitcher(db),
        idp_repo=SqlAlchemyTenantIdPRepository(db),
        discovery_client=HttpxOIDCDiscoveryClient(),
        token_client=HttpxOIDCTokenClient(),
        id_token_verifier=PyJWTOIDCIdTokenVerifier(),
        provisioning_repo=SqlAlchemyOIDCProvisioningRepository(
            db, role_repository=CachedTenantRoleRepository(db, redis)
        ),
        exchange_store=RedisOIDCExchangeStore(redis),
        encryption_key=_resolve_idp_encryption_key(),
        redirect_uri=settings.OIDC_REDIRECT_URI,
        frontend_url=settings.FRONTEND_URL,
    )


def get_exchange_oidc_code_use_case(
    db: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> ExchangeOIDCCode:
    return ExchangeOIDCCode(
        exchange_store=RedisOIDCExchangeStore(redis),
        schema_switcher=SqlAlchemyTenantSchemaSwitcher(db),
        user_repository=SqlAlchemyTenantUserRepository(db),
        refresh_token_repository=SqlAlchemyTenantRefreshTokenRepository(db),
        role_repository=CachedTenantRoleRepository(db, redis),
        access_token_ttl_seconds=settings.ACCESS_TOKEN_TTL_SECONDS,
        refresh_token_ttl_seconds=settings.REFRESH_TOKEN_TTL_SECONDS,
        jwt_secret_key=settings.SECRET_KEY.get_secret_value(),
        jwt_algorithm=settings.ALGORITHM,
    )


def get_complete_onboarding_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> CompleteOnboarding:
    return CompleteOnboarding(
        user_repository=SqlAlchemyTenantUserRepository(ctx.session),
        unit_repository=SqlAlchemyTenantOrganisationUnitRepository(ctx.session),
        refresh_token_repository=SqlAlchemyTenantRefreshTokenRepository(ctx.session),
        role_repository=CachedTenantRoleRepository(ctx.session, redis),
        access_token_ttl_seconds=settings.ACCESS_TOKEN_TTL_SECONDS,
        refresh_token_ttl_seconds=settings.REFRESH_TOKEN_TTL_SECONDS,
        jwt_secret_key=settings.SECRET_KEY.get_secret_value(),
        jwt_algorithm=settings.ALGORITHM,
    )


def get_current_user_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> GetCurrentUser:
    return GetCurrentUser(
        user_repository=SqlAlchemyTenantUserRepository(ctx.session),
        role_repository=CachedTenantRoleRepository(ctx.session, redis),
    )


_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str


async def require_authenticated_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(_bearer_scheme),
    ],
) -> AuthenticatedUser:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_access_token(
            credentials.credentials,
            secret_key=settings.SECRET_KEY.get_secret_value(),
            algorithm=settings.ALGORITHM,
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token is invalid or expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = payload.get("sub")
    if payload.get("token_use") != "access" or not isinstance(user_id, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token is invalid or expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthenticatedUser(user_id=user_id)


async def get_current_user(
    auth_user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    use_case: Annotated[GetCurrentUser, Depends(get_current_user_use_case)],
) -> CurrentUserContext:
    """Load fresh user role, org unit, onboarding state, and DB permissions."""
    from uuid import UUID

    return await use_case.execute(
        user_id=UUID(auth_user.user_id),
        subdomain=ctx.subdomain,
    )


require_permission = build_require_permission(get_current_user)


def get_list_permissions_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListPermissions:
    return ListPermissions(SqlAlchemyRolePermissionRepository(ctx.session))


def get_list_roles_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListRoles:
    return ListRoles(SqlAlchemyRolePermissionRepository(ctx.session))


def get_role_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> GetRole:
    return GetRole(SqlAlchemyRolePermissionRepository(ctx.session))


def get_assign_role_permissions_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> AssignRolePermissions:
    return AssignRolePermissions(SqlAlchemyRolePermissionRepository(ctx.session))


def get_revoke_role_permission_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RevokeRolePermission:
    return RevokeRolePermission(SqlAlchemyRolePermissionRepository(ctx.session))


def get_replace_role_permissions_use_case(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ReplaceRolePermissions:
    return ReplaceRolePermissions(SqlAlchemyRolePermissionRepository(ctx.session))
