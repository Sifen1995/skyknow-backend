import hashlib
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID, uuid4

from app.core.security import create_access_token, verify_password
from app.modules.identity.application.dtos import (
    CurrentUserContext,
    TenantLoginRequest,
    TenantLoginResult,
    TenantLogoutRequest,
    TenantRefreshRequest,
    TenantRefreshResult,
    TenantUserProfile,
)
from app.modules.identity.application.errors import (
    OnboardingAlreadyCompletedError,
    OrganisationUnitNotFoundError,
    TenantAuthenticationFailedError,
    TenantRefreshTokenInvalidError,
    TenantUserDisabledError,
    TenantUserPendingError,
)
from app.modules.identity.application.validations.auth import (
    validate_tenant_login_request,
)
from app.modules.identity.domain.enums import UserStatus
from app.modules.identity.domain.models import User
from app.modules.identity.domain.repository import (
    OrganisationUnitRepository,
    TenantIdentityRepository,
    TenantRefreshTokenRepository,
    TenantRoleRepository,
    TenantUserRepository,
)


async def _resolve_user_permissions(
    user: User,
    role_repository: TenantRoleRepository | None,
) -> list[str]:
    if user.role_id is not None and role_repository is not None:
        return sorted(await role_repository.get_permissions_for_role(user.role_id))
    return []


async def issue_tenant_login_tokens(
    *,
    user: User,
    subdomain: str,
    refresh_token_repository: TenantRefreshTokenRepository,
    role_repository: TenantRoleRepository | None,
    access_token_ttl_seconds: int,
    refresh_token_ttl_seconds: int,
    jwt_secret_key: str,
    jwt_algorithm: str,
    now: datetime | None = None,
) -> TenantLoginResult:
    """Resolve role claims, rotate refresh token family, and sign JWT access token."""
    role_name = "member"
    is_admin = False
    if user.role_id is not None and role_repository is not None:
        role_record = await role_repository.get_by_id(user.role_id, subdomain=subdomain)
        if role_record is not None:
            role_name = role_record.name
            is_admin = role_name == "admin"
    elif user.role is not None:
        role_name = (
            user.role.name.value
            if hasattr(user.role.name, "value")
            else str(user.role.name)
        )
        is_admin = role_name == "admin"

    issued_at = now or datetime.now(UTC)
    await refresh_token_repository.revoke_all_for_user(user.id)

    family_id = uuid4()
    raw_refresh_token = token_urlsafe(64)
    secret_hash = hashlib.sha256(raw_refresh_token.encode()).hexdigest()
    expires_at = issued_at + timedelta(seconds=refresh_token_ttl_seconds)

    await refresh_token_repository.store_refresh_token(
        family_id=family_id,
        user_id=user.id,
        secret_hash=secret_hash,
        expires_at=expires_at,
    )

    access_token = create_access_token(
        str(user.id),
        secret_key=jwt_secret_key,
        algorithm=jwt_algorithm,
        expires_seconds=access_token_ttl_seconds,
        extra_claims={
            "tenant": subdomain,
            "role": role_name,
            "is_admin": is_admin,
            "email": user.email,
            "org_unit_id": (
                str(user.organisation_unit_id)
                if user.organisation_unit_id is not None
                else None
            ),
            "onboarding_required": bool(user.onboarding_required),
        },
    )

    permissions = await _resolve_user_permissions(user, role_repository)
    user_status_val = (
        user.status.value if hasattr(user.status, "value") else str(user.status)
    )
    user_profile = TenantUserProfile(
        id=user.id,
        name=user.name,
        email=user.email,
        role=role_name,
        organisation_unit_id=user.organisation_unit_id,
        status=user_status_val,
        is_admin=is_admin,
        permissions=permissions,
    )

    return TenantLoginResult(
        user=user_profile,
        access_token=access_token,
        refresh_token=raw_refresh_token,
        family_id=family_id,
        current_generation=1,
        expires_in=access_token_ttl_seconds,
    )


class TenantLogin:
    """Authenticates both regular tenant users and tenant administrators.

    Determines role and admin status via role_id attached to the user,
    utilizing Redis-cached role lookups.
    """

    def __init__(
        self,
        user_repository: TenantUserRepository,
        identity_repository: TenantIdentityRepository,
        refresh_token_repository: TenantRefreshTokenRepository,
        access_token_ttl_seconds: int,
        refresh_token_ttl_seconds: int,
        jwt_secret_key: str,
        jwt_algorithm: str,
        role_repository: TenantRoleRepository | None = None,
    ) -> None:
        self._user_repo = user_repository
        self._identity_repo = identity_repository
        self._refresh_token_repo = refresh_token_repository
        self._access_token_ttl_seconds = access_token_ttl_seconds
        self._refresh_token_ttl_seconds = refresh_token_ttl_seconds
        self._jwt_secret_key = jwt_secret_key
        self._jwt_algorithm = jwt_algorithm
        self._role_repo = role_repository

    async def execute(
        self, request: TenantLoginRequest, *, subdomain: str
    ) -> TenantLoginResult:
        validated = validate_tenant_login_request(request)

        user = await self._user_repo.get_by_email(validated.email)
        if user is None:
            raise TenantAuthenticationFailedError("Invalid email or password")

        if user.status == UserStatus.DISABLED:
            raise TenantUserDisabledError("Your user account has been disabled")
        if user.status == UserStatus.PENDING:
            raise TenantUserPendingError("Your user account is pending approval")

        identity = await self._identity_repo.get_standalone_identity(user.id)
        if (
            identity is None
            or not identity.password_hash
            or not verify_password(validated.password, identity.password_hash)
        ):
            raise TenantAuthenticationFailedError("Invalid email or password")

        now = datetime.now(UTC)
        await self._user_repo.update_last_login(user, now)
        return await issue_tenant_login_tokens(
            user=user,
            subdomain=subdomain,
            refresh_token_repository=self._refresh_token_repo,
            role_repository=self._role_repo,
            access_token_ttl_seconds=self._access_token_ttl_seconds,
            refresh_token_ttl_seconds=self._refresh_token_ttl_seconds,
            jwt_secret_key=self._jwt_secret_key,
            jwt_algorithm=self._jwt_algorithm,
            now=now,
        )


# Backwards compatibility alias
TenantAdminLogin = TenantLogin


class TenantRefreshTokenUseCase:
    def __init__(
        self,
        user_repository: TenantUserRepository,
        refresh_token_repository: TenantRefreshTokenRepository,
        access_token_ttl_seconds: int,
        refresh_token_ttl_seconds: int,
        jwt_secret_key: str,
        jwt_algorithm: str,
        role_repository: TenantRoleRepository | None = None,
    ) -> None:
        self._user_repo = user_repository
        self._refresh_token_repo = refresh_token_repository
        self._access_token_ttl_seconds = access_token_ttl_seconds
        self._refresh_token_ttl_seconds = refresh_token_ttl_seconds
        self._jwt_secret_key = jwt_secret_key
        self._jwt_algorithm = jwt_algorithm
        self._role_repo = role_repository

    async def execute(
        self, request: TenantRefreshRequest, *, subdomain: str
    ) -> TenantRefreshResult:
        record = await self._refresh_token_repo.get_refresh_token(request.family_id)
        now = datetime.now(UTC)

        if record is None or record.revoked_at is not None or record.expires_at <= now:
            raise TenantRefreshTokenInvalidError("Refresh token is invalid or expired")

        presented_hash = hashlib.sha256(request.refresh_token.encode()).hexdigest()
        if (
            record.current_generation != request.count
            or record.secret_hash != presented_hash
        ):
            await self._refresh_token_repo.revoke_refresh_token(request.family_id)
            raise TenantRefreshTokenInvalidError(
                "Refresh token is invalid or has been compromised"
            )

        user = await self._user_repo.get_by_id(record.user_id)
        if user is None:
            raise TenantAuthenticationFailedError("User no longer exists")
        if user.status != UserStatus.ACTIVE:
            raise TenantUserDisabledError("User account is not active")

        new_raw_token = token_urlsafe(64)
        new_secret_hash = hashlib.sha256(new_raw_token.encode()).hexdigest()
        new_expires_at = now + timedelta(seconds=self._refresh_token_ttl_seconds)

        new_generation = await self._refresh_token_repo.rotate_refresh_token(
            family_id=request.family_id,
            new_secret_hash=new_secret_hash,
            new_expires_at=new_expires_at,
        )

        role_name = str(user.role.name) if user.role else "user"
        access_token = create_access_token(
            str(user.id),
            secret_key=self._jwt_secret_key,
            algorithm=self._jwt_algorithm,
            expires_seconds=self._access_token_ttl_seconds,
            extra_claims={
                "tenant": subdomain,
                "role": role_name,
                "email": user.email,
                "org_unit_id": (
                    str(user.organisation_unit_id)
                    if user.organisation_unit_id is not None
                    else None
                ),
            },
        )

        permissions = await _resolve_user_permissions(user, self._role_repo)
        return TenantRefreshResult(
            access_token=access_token,
            refresh_token=new_raw_token,
            family_id=request.family_id,
            current_generation=new_generation,
            expires_in=self._access_token_ttl_seconds,
            permissions=permissions,
        )


class TenantLogout:
    def __init__(
        self,
        refresh_token_repository: TenantRefreshTokenRepository,
    ) -> None:
        self._refresh_token_repo = refresh_token_repository

    async def execute(self, request: TenantLogoutRequest) -> None:
        await self._refresh_token_repo.revoke_refresh_token(request.family_id)


class CompleteOnboarding:
    """Completes one-time SSO onboarding and issues refreshed session tokens."""

    def __init__(
        self,
        *,
        user_repository: TenantUserRepository,
        unit_repository: OrganisationUnitRepository,
        refresh_token_repository: TenantRefreshTokenRepository,
        role_repository: TenantRoleRepository | None,
        access_token_ttl_seconds: int,
        refresh_token_ttl_seconds: int,
        jwt_secret_key: str,
        jwt_algorithm: str,
    ) -> None:
        self._user_repo = user_repository
        self._unit_repo = unit_repository
        self._refresh_token_repo = refresh_token_repository
        self._role_repo = role_repository
        self._access_token_ttl_seconds = access_token_ttl_seconds
        self._refresh_token_ttl_seconds = refresh_token_ttl_seconds
        self._jwt_secret_key = jwt_secret_key
        self._jwt_algorithm = jwt_algorithm

    async def execute(
        self,
        *,
        user_id: UUID,
        organisation_unit_id: UUID,
        subdomain: str,
    ) -> TenantLoginResult:
        user = await self._user_repo.get_by_id(user_id)
        if user is None:
            raise TenantAuthenticationFailedError("Authenticated user not found")
        if user.status == UserStatus.DISABLED or str(user.status) == "disabled":
            raise TenantUserDisabledError("Your user account has been disabled")
        if not user.onboarding_required:
            raise OnboardingAlreadyCompletedError(
                "Onboarding has already been completed for this account."
            )

        org_unit = await self._unit_repo.get_by_id(organisation_unit_id)
        if org_unit is None:
            raise OrganisationUnitNotFoundError(
                f"Organisation unit '{organisation_unit_id}' was not found."
            )

        await self._user_repo.complete_onboarding(
            user_id=user.id,
            organisation_unit_id=organisation_unit_id,
            updated_at=datetime.now(UTC),
        )
        user.organisation_unit_id = organisation_unit_id
        user.onboarding_required = False

        return await issue_tenant_login_tokens(
            user=user,
            subdomain=subdomain,
            refresh_token_repository=self._refresh_token_repo,
            role_repository=self._role_repo,
            access_token_ttl_seconds=self._access_token_ttl_seconds,
            refresh_token_ttl_seconds=self._refresh_token_ttl_seconds,
            jwt_secret_key=self._jwt_secret_key,
            jwt_algorithm=self._jwt_algorithm,
        )


class GetCurrentUser:
    """Loads fresh user role, org unit, and onboarding state from the tenant DB."""

    def __init__(
        self,
        *,
        user_repository: TenantUserRepository,
        role_repository: TenantRoleRepository | None = None,
    ) -> None:
        self._user_repo = user_repository
        self._role_repo = role_repository

    async def execute(self, *, user_id: UUID, subdomain: str) -> CurrentUserContext:
        user = await self._user_repo.get_by_id(user_id)
        if user is None:
            raise TenantAuthenticationFailedError("Authenticated user not found")
        if user.status == UserStatus.DISABLED or str(user.status) == "disabled":
            raise TenantUserDisabledError("Your user account has been disabled")

        role_name = "viewer"
        if user.role is not None:
            role_name = (
                user.role.name.value
                if hasattr(user.role.name, "value")
                else str(user.role.name)
            )
        elif user.role_id is not None and self._role_repo is not None:
            role_record = await self._role_repo.get_by_id(
                user.role_id, subdomain=subdomain
            )
            if role_record is not None:
                role_name = role_record.name

        permissions: set[str] = set()
        if user.role_id is not None and self._role_repo is not None:
            permissions = await self._role_repo.get_permissions_for_role(user.role_id)

        user_status_val = (
            user.status.value if hasattr(user.status, "value") else str(user.status)
        )
        return CurrentUserContext(
            user_id=user.id,
            email=user.email,
            name=user.name,
            role_name=role_name,
            organisation_unit_id=user.organisation_unit_id,
            onboarding_required=bool(user.onboarding_required),
            status=user_status_val,
            permissions=frozenset(permissions),
        )
