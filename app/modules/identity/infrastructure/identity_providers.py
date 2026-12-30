import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
import jwt
from redis.asyncio import Redis
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import set_tenant_search_path
from app.modules.identity.application.errors import (
    SystemRoleNotFoundError,
    TenantInactiveError,
    TenantNotFoundError,
    TenantUserDisabledError,
)
from app.modules.identity.domain.enums import SystemRole, UserStatus
from app.modules.identity.domain.models import (
    GroupMapping,
    IdentityProvider,
    Role,
    User,
    UserIdentity,
)
from app.modules.identity.domain.repository import (
    OIDCDiscoveryFetchError,
    OIDCExchangeRecord,
    OIDCIdTokenVerificationError,
    OIDCStateRecord,
    OIDCTokenExchangeError,
    TenantRoleRepository,
)


class SqlAlchemyTenantIdPRepository:
    """SQLAlchemy adapter for tenant-scoped identity_providers queries."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_all(self) -> list[IdentityProvider]:
        result = await self._session.execute(
            select(IdentityProvider).order_by(IdentityProvider.created_at.asc())
        )
        return list(result.scalars().all())

    async def list_active(self) -> list[IdentityProvider]:
        result = await self._session.execute(
            select(IdentityProvider)
            .where(IdentityProvider.is_active.is_(True))
            .order_by(IdentityProvider.created_at.asc())
        )
        return list(result.scalars().all())

    async def get_by_id(self, idp_id: UUID) -> IdentityProvider | None:
        result = await self._session.execute(
            select(IdentityProvider).where(IdentityProvider.id == idp_id)
        )
        return result.scalar_one_or_none()

    async def get_by_name(self, name: str) -> IdentityProvider | None:
        result = await self._session.execute(
            select(IdentityProvider).where(
                func.lower(IdentityProvider.name) == name.lower()
            )
        )
        return result.scalar_one_or_none()

    async def get_active_autologin(self) -> IdentityProvider | None:
        result = await self._session.execute(
            select(IdentityProvider).where(
                IdentityProvider.auto_login_enabled.is_(True),
                IdentityProvider.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def disable_all_autologin(self, *, exclude_id: UUID | None = None) -> None:
        stmt = (
            update(IdentityProvider)
            .where(IdentityProvider.auto_login_enabled.is_(True))
            .values(auto_login_enabled=False)
        )
        if exclude_id is not None:
            stmt = stmt.where(IdentityProvider.id != exclude_id)
        await self._session.execute(stmt)
        await self._session.flush()

    async def create(self, provider: IdentityProvider) -> IdentityProvider:
        self._session.add(provider)
        await self._session.flush()
        await self._session.refresh(provider)
        return provider

    async def update(self, provider: IdentityProvider) -> IdentityProvider:
        self._session.add(provider)
        await self._session.flush()
        await self._session.refresh(provider)
        return provider

    async def has_user_identities(self, idp_id: UUID) -> bool:
        result = await self._session.execute(
            select(func.count())
            .select_from(UserIdentity)
            .where(UserIdentity.identity_provider_id == idp_id)
        )
        return (result.scalar() or 0) > 0

    async def delete(self, provider: IdentityProvider) -> None:
        await self._session.delete(provider)
        await self._session.flush()


class HttpxOIDCDiscoveryClient:
    """HTTPX adapter for fetching OIDC /.well-known/openid-configuration documents."""

    def __init__(self, timeout: float = 8.0) -> None:
        self._timeout = timeout

    async def fetch_configuration(self, issuer_url: str) -> dict[str, Any]:
        base_url = str(issuer_url).rstrip("/")
        discovery_url = f"{base_url}/.well-known/openid-configuration"

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, follow_redirects=True
            ) as client:
                response = await client.get(discovery_url)
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            raise OIDCDiscoveryFetchError(
                "Connection timed out while reaching the Identity Provider."
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise OIDCDiscoveryFetchError(
                f"IdP returned HTTP {exc.response.status_code} for /.well-known/openid-configuration."
            ) from exc
        except ValueError as exc:
            raise OIDCDiscoveryFetchError("IdP did not return valid JSON.") from exc
        except httpx.RequestError as exc:
            raise OIDCDiscoveryFetchError(f"Network error: {exc}") from exc

        if not isinstance(data, dict):
            raise OIDCDiscoveryFetchError(
                "IdP discovery response must be a JSON object."
            )
        return data


class RedisOIDCStateStore:
    """Redis adapter for storing short-lived OIDC login state and nonce."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save_state(
        self,
        *,
        state: str,
        tenant_slug: str,
        idp_id: UUID,
        nonce: str,
        ttl_seconds: int = 600,
    ) -> None:
        key = f"oidc:state:{state}"
        payload = json.dumps(
            {
                "tenant_slug": tenant_slug,
                "idp_id": str(idp_id),
                "nonce": nonce,
            }
        )
        await self._redis.setex(key, ttl_seconds, payload)

    async def consume_state(self, state: str) -> OIDCStateRecord | None:
        key = f"oidc:state:{state}"
        raw = await self._redis.getdel(key)
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            return OIDCStateRecord(
                tenant_slug=str(data["tenant_slug"]),
                idp_id=UUID(str(data["idp_id"])),
                nonce=str(data["nonce"]),
            )
        except (ValueError, KeyError, TypeError):
            return None


class HttpxOIDCTokenClient:
    """HTTPX adapter for exchanging OIDC authorization codes for tokens."""

    def __init__(self, timeout: float = 10.0) -> None:
        self._timeout = timeout

    async def exchange_code(
        self,
        *,
        token_endpoint: str,
        code: str,
        redirect_uri: str,
        client_id: str,
        client_secret: str | None = None,
    ) -> dict[str, Any]:
        form_data: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
        }
        if client_secret is not None:
            form_data["client_secret"] = client_secret

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    token_endpoint,
                    data=form_data,
                    headers={"Accept": "application/json"},
                )
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            raise OIDCTokenExchangeError(
                "Connection timed out while exchanging OIDC authorization code."
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise OIDCTokenExchangeError(
                f"IdP token_endpoint returned HTTP {exc.response.status_code}."
            ) from exc
        except ValueError as exc:
            raise OIDCTokenExchangeError(
                "IdP token_endpoint did not return valid JSON."
            ) from exc
        except httpx.RequestError as exc:
            raise OIDCTokenExchangeError(
                f"Network error during OIDC token exchange: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise OIDCTokenExchangeError(
                "IdP token_endpoint response must be a JSON object."
            )
        return data


class PyJWTOIDCIdTokenVerifier:
    """PyJWT adapter for verifying OIDC ID tokens against remote JWKS."""

    ALLOWED_ALGORITHMS = ("RS256", "ES256")

    def _verify_sync(
        self,
        *,
        id_token: str,
        jwks_uri: str,
        issuer: str,
        client_id: str,
        nonce: str,
    ) -> dict[str, Any]:
        jwk_client = jwt.PyJWKClient(jwks_uri)
        try:
            signing_key = jwk_client.get_signing_key_from_jwt(id_token)
            claims: dict[str, Any] = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=list(self.ALLOWED_ALGORITHMS),
                audience=client_id,
                issuer=issuer,
                options={
                    "require": ["exp", "iss", "aud", "sub"],
                    "verify_exp": True,
                    "verify_iss": True,
                    "verify_aud": True,
                },
            )
        except jwt.PyJWTError as exc:
            raise OIDCIdTokenVerificationError(
                f"ID token verification failed: {exc}"
            ) from exc

        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or token_nonce != nonce:
            raise OIDCIdTokenVerificationError(
                "ID token nonce does not match expected session nonce."
            )
        return claims

    async def verify_id_token(
        self,
        *,
        id_token: str,
        jwks_uri: str,
        issuer: str,
        client_id: str,
        nonce: str,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._verify_sync,
            id_token=id_token,
            jwks_uri=jwks_uri,
            issuer=issuer,
            client_id=client_id,
            nonce=nonce,
        )


class SqlAlchemyTenantSchemaSwitcher:
    """Switches PostgreSQL search_path to the tenant schema resolved from Redis state."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def activate_tenant_schema(self, tenant_slug: str) -> None:
        clean_slug = tenant_slug.strip().lower()
        result = await self._session.execute(
            text("SELECT status FROM public.tenants WHERE subdomain = :slug"),
            {"slug": clean_slug},
        )
        row = result.first()
        if row is None:
            raise TenantNotFoundError(f"Tenant '{clean_slug}' was not found.")
        if str(row[0]) != "active":
            raise TenantInactiveError(f"Tenant '{clean_slug}' is currently {row[0]}.")

        clean_schema = re.sub(r"[^a-z0-9]", "_", clean_slug).strip("_")
        schema_name = f"tenant_{clean_schema}"
        await set_tenant_search_path(self._session, schema_name)


class RedisOIDCExchangeStore:
    """Redis adapter for storing short-lived one-time OIDC exchange codes."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save_exchange_code(
        self,
        *,
        code: str,
        user_id: UUID,
        tenant_slug: str,
        onboarding_required: bool,
        ttl_seconds: int = 60,
    ) -> None:
        key = f"oidc:exchange:{code}"
        payload = json.dumps(
            {
                "user_id": str(user_id),
                "tenant_slug": tenant_slug,
                "onboarding_required": onboarding_required,
            }
        )
        await self._redis.setex(key, ttl_seconds, payload)

    async def consume_exchange_code(self, code: str) -> OIDCExchangeRecord | None:
        key = f"oidc:exchange:{code}"
        raw = await self._redis.getdel(key)
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            return OIDCExchangeRecord(
                user_id=UUID(str(data["user_id"])),
                tenant_slug=str(data["tenant_slug"]),
                onboarding_required=bool(data["onboarding_required"]),
            )
        except (ValueError, KeyError, TypeError):
            return None


@dataclass(frozen=True)
class _JITClaims:
    idp_id: UUID
    sub: str
    email: str
    name: str
    groups: list[str]


async def resolve_group_mapping(
    db: AsyncSession, idp_id: UUID, external_groups: list[str]
) -> tuple[UUID | None, UUID | None]:
    """Resolve highest-priority org unit and role independently from group_mappings."""
    normalized_groups = [
        g.strip().lower() for g in external_groups if isinstance(g, str) and g.strip()
    ]
    if not normalized_groups:
        return (None, None)

    stmt = (
        select(GroupMapping.organisation_unit_id, GroupMapping.role_id)
        .where(
            GroupMapping.identity_provider_id == idp_id,
            func.lower(func.btrim(GroupMapping.external_group_key)).in_(
                normalized_groups
            ),
        )
        .order_by(GroupMapping.priority.asc())
    )
    rows = (await db.execute(stmt)).all()

    org_unit_id: UUID | None = None
    role_id: UUID | None = None
    for row_org_unit_id, row_role_id in rows:
        if org_unit_id is None and row_org_unit_id is not None:
            org_unit_id = row_org_unit_id
        if role_id is None and row_role_id is not None:
            role_id = row_role_id
        if org_unit_id is not None and role_id is not None:
            break

    return (org_unit_id, role_id)


async def _sync_existing_user_from_groups(
    db: AsyncSession,
    user: User,
    claims: Any,
    now: datetime,
) -> None:
    """Update last_login_at and sync mapped org unit/role when onboarding is pending."""
    update_values: dict[str, Any] = {"last_login_at": now, "updated_at": now}
    if user.onboarding_required:
        org_unit_id, role_id = await resolve_group_mapping(
            db, claims.idp_id, list(claims.groups)
        )
        if org_unit_id is not None:
            update_values["organisation_unit_id"] = org_unit_id
            update_values["onboarding_required"] = False
            user.organisation_unit_id = org_unit_id
            user.onboarding_required = False
        if role_id is not None:
            update_values["role_id"] = role_id
            user.role_id = role_id

    await db.execute(update(User).where(User.id == user.id).values(**update_values))
    user.last_login_at = now
    user.updated_at = now


async def jit_provision_user(
    db: AsyncSession,
    claims: Any,
    *,
    role_repository: TenantRoleRepository | None = None,
    tenant_slug: str | None = None,
) -> User:
    """Atomically resolve, link, or JIT-provision a tenant user from OIDC claims."""
    now = datetime.now(UTC)

    # Case 1: Returning SSO user
    returning_stmt = (
        select(User)
        .join(UserIdentity, UserIdentity.user_id == User.id)
        .where(
            UserIdentity.identity_provider_id == claims.idp_id,
            UserIdentity.provider_user_id == claims.sub,
        )
    )
    user = (await db.execute(returning_stmt)).scalar_one_or_none()
    if user is not None:
        if user.status == UserStatus.DISABLED or str(user.status) == "disabled":
            raise TenantUserDisabledError("Your user account has been disabled")
        await _sync_existing_user_from_groups(db, user, claims, now)
        await db.commit()
        return user

    # Case 2: Existing user by email (account linking)
    existing_user = (
        await db.execute(select(User).where(User.email == claims.email))
    ).scalar_one_or_none()
    if existing_user is not None:
        if (
            existing_user.status == UserStatus.DISABLED
            or str(existing_user.status) == "disabled"
        ):
            raise TenantUserDisabledError("Your user account has been disabled")
        link_stmt = (
            pg_insert(UserIdentity)
            .values(
                user_id=existing_user.id,
                identity_provider_id=claims.idp_id,
                provider_user_id=claims.sub,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "identity_provider_id"])
        )
        await db.execute(link_stmt)
        await _sync_existing_user_from_groups(db, existing_user, claims, now)
        await db.commit()
        return existing_user

    # Case 3: Brand-new user (JIT create)
    org_unit_id, role_id = await resolve_group_mapping(
        db, claims.idp_id, list(claims.groups)
    )
    if role_id is None:
        resolved_slug = tenant_slug or getattr(claims, "tenant_slug", None)
        if role_repository is not None and resolved_slug:
            roles = await role_repository.get_all(subdomain=resolved_slug)
            viewer_role = next(
                (r for r in roles if r.name == SystemRole.VIEWER.value), None
            )
            if viewer_role is None:
                raise SystemRoleNotFoundError(
                    f"Default system role 'viewer' is missing from tenant '{resolved_slug}'."
                )
            role_id = viewer_role.id
        else:
            viewer_row = (
                await db.execute(
                    select(Role.id).where(Role.name == SystemRole.VIEWER.value)
                )
            ).scalar_one_or_none()
            if viewer_row is None:
                raise SystemRoleNotFoundError(
                    "Default system role 'viewer' is missing from the tenant schema."
                )
            role_id = viewer_row
    onboarding_required = org_unit_id is None
    new_user = User(
        organisation_unit_id=org_unit_id,
        role_id=role_id,
        name=claims.name,
        email=claims.email,
        status=UserStatus.ACTIVE,
        onboarding_required=onboarding_required,
        last_login_at=now,
    )
    db.add(new_user)
    await db.flush()
    db.add(
        UserIdentity(
            user_id=new_user.id,
            identity_provider_id=claims.idp_id,
            provider_user_id=claims.sub,
            password_hash=None,
        )
    )
    await db.commit()
    await db.refresh(new_user)
    return new_user


class SqlAlchemyOIDCProvisioningRepository:
    """SQLAlchemy adapter for OIDC group mapping and JIT user provisioning."""

    def __init__(
        self,
        session: AsyncSession,
        role_repository: TenantRoleRepository | None = None,
    ) -> None:
        self._session = session
        self._role_repo = role_repository

    async def resolve_group_mapping(
        self, idp_id: UUID, external_groups: list[str]
    ) -> tuple[UUID | None, UUID | None]:
        return await resolve_group_mapping(self._session, idp_id, external_groups)

    async def jit_provision_user(
        self,
        *,
        idp_id: UUID,
        tenant_slug: str,
        sub: str,
        email: str,
        name: str,
        groups: list[str],
    ) -> User:
        return await jit_provision_user(
            self._session,
            _JITClaims(
                idp_id=idp_id,
                sub=sub,
                email=email,
                name=name,
                groups=groups,
            ),
            role_repository=self._role_repo,
            tenant_slug=tenant_slug,
        )
