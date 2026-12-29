import json
import logging
from datetime import UTC, datetime
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import cast, delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.types import String

from app.core.errors import ApplicationError
from app.modules.identity.domain.enums import IdPType
from app.modules.identity.domain.models import (
    IdentityProvider,
    PublicPermission,
    Role,
    RolePermission,
    TenantRefreshToken,
    User,
    UserIdentity,
)
from app.modules.identity.domain.repository import (
    PermissionCatalogRecord,
    RoleRecord,
    RoleWithPermissionsRecord,
    TenantRefreshTokenRecord,
)

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 3600  # Cache roles for 1 hour


class TenantRefreshTokenStoreError(ApplicationError):
    """Raised when a tenant refresh token write is rejected by the database."""

    status_code = 500
    code = "refresh_token_store_error"


class SqlAlchemyTenantUserRepository:
    """SQLAlchemy implementation of TenantUserRepository.

    Executes against the active tenant schema set via PostgreSQL search_path.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_email(self, email: str) -> User | None:
        result = await self._session.execute(
            select(User).options(joinedload(User.role)).where(User.email == email)
        )
        return result.unique().scalar_one_or_none()

    async def get_by_id(self, user_id: UUID) -> User | None:
        result = await self._session.execute(
            select(User).options(joinedload(User.role)).where(User.id == user_id)
        )
        return result.unique().scalar_one_or_none()

    async def update_last_login(self, user: User, timestamp: datetime) -> None:
        """In-place HOT update: only update unindexed 'last_login_at' column."""
        await self._session.execute(
            update(User).where(User.id == user.id).values(last_login_at=timestamp)
        )
        user.last_login_at = timestamp
        await self._session.flush()

    async def complete_onboarding(
        self, user_id: UUID, organisation_unit_id: UUID, updated_at: datetime
    ) -> None:
        """Assign organisation_unit_id and clear onboarding_required for a user."""
        await self._session.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                organisation_unit_id=organisation_unit_id,
                onboarding_required=False,
                updated_at=updated_at,
            )
        )
        await self._session.flush()


class SqlAlchemyTenantIdentityRepository:
    """SQLAlchemy implementation of TenantIdentityRepository.

    Executes against the active tenant schema set via PostgreSQL search_path.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_standalone_identity(self, user_id: UUID) -> UserIdentity | None:
        result = await self._session.execute(
            select(UserIdentity)
            .join(
                IdentityProvider,
                UserIdentity.identity_provider_id == IdentityProvider.id,
            )
            .where(
                UserIdentity.user_id == user_id,
                cast(IdentityProvider.type, String) == IdPType.STANDALONE.value,
            )
        )
        return result.scalar_one_or_none()

    async def get_identity_by_provider(
        self, identity_provider_id: UUID, provider_user_id: str
    ) -> UserIdentity | None:
        result = await self._session.execute(
            select(UserIdentity).where(
                UserIdentity.identity_provider_id == identity_provider_id,
                UserIdentity.provider_user_id == provider_user_id,
            )
        )
        return result.scalar_one_or_none()


class SqlAlchemyTenantRefreshTokenRepository:
    """SQLAlchemy implementation of TenantRefreshTokenRepository.

    Executes against the active tenant schema set via PostgreSQL search_path.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def store_refresh_token(
        self,
        *,
        family_id: UUID,
        user_id: UUID,
        secret_hash: str,
        expires_at: datetime,
    ) -> None:
        """Insert a new refresh token family row in the tenant schema."""
        self._session.add(
            TenantRefreshToken(
                family_id=family_id,
                user_id=user_id,
                secret_hash=secret_hash,
                expires_at=expires_at,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as exc:
            logger.error(
                "Failed to store session record for user %s (error=%s)",
                user_id,
                type(exc).__name__,
            )
            raise TenantRefreshTokenStoreError(
                "Could not store refresh token — database rejected the write."
            ) from exc

    async def get_refresh_token(
        self, family_id: UUID
    ) -> TenantRefreshTokenRecord | None:
        """Fetch the token family row by family_id in the tenant schema."""
        result = await self._session.execute(
            select(TenantRefreshToken).where(TenantRefreshToken.family_id == family_id)
        )
        token = result.scalar_one_or_none()
        if token is None:
            return None
        return TenantRefreshTokenRecord(
            user_id=token.user_id,
            family_id=token.family_id,
            current_generation=token.current_generation,
            secret_hash=token.secret_hash,
            expires_at=token.expires_at,
            revoked_at=token.revoked_at,
        )

    async def rotate_refresh_token(
        self,
        *,
        family_id: UUID,
        new_secret_hash: str,
        new_expires_at: datetime,
    ) -> int:
        """Atomically increment current_generation and store the new secret hash."""
        result = await self._session.execute(
            update(TenantRefreshToken)
            .where(
                TenantRefreshToken.family_id == family_id,
                TenantRefreshToken.revoked_at.is_(None),
            )
            .values(
                secret_hash=new_secret_hash,
                expires_at=new_expires_at,
                current_generation=TenantRefreshToken.current_generation + 1,
                updated_at=datetime.now(UTC),
            )
            .returning(TenantRefreshToken.current_generation)
        )
        new_generation = result.scalar_one_or_none()
        if new_generation is None:
            raise TenantRefreshTokenStoreError(
                "Refresh token rotation failed — token not found or already revoked."
            )
        return new_generation

    async def revoke_refresh_token(self, family_id: UUID) -> None:
        """Mark a token family as revoked by setting revoked_at."""
        await self._session.execute(
            update(TenantRefreshToken)
            .where(
                TenantRefreshToken.family_id == family_id,
                TenantRefreshToken.revoked_at.is_(None),
            )
            .values(
                revoked_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        await self._session.commit()

    async def revoke_all_for_user(self, user_id: UUID) -> None:
        """Revoke all active token families for a user in the tenant schema."""
        await self._session.execute(
            update(TenantRefreshToken)
            .where(
                TenantRefreshToken.user_id == user_id,
                TenantRefreshToken.revoked_at.is_(None),
            )
            .values(
                revoked_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        await self._session.flush()


class CachedTenantRoleRepository:
    """Repository for tenant roles backed by Redis cache and PostgreSQL."""

    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self._session = session
        self._redis = redis

    async def get_by_id(self, role_id: UUID, *, subdomain: str) -> RoleRecord | None:
        """Fetch role by ID. Checks Redis cache first, falls back to DB."""
        cache_key = f"tenant:{subdomain}:role:{role_id}"
        try:
            cached = await self._redis.get(cache_key)
            if cached:
                data = json.loads(cached)
                return RoleRecord(
                    id=UUID(data["id"]),
                    name=data["name"],
                    scope=data["scope"],
                    description=data.get("description"),
                    is_system=bool(data.get("is_system", False)),
                )
        except (RedisError, json.JSONDecodeError, KeyError) as exc:
            logger.warning(
                "Redis lookup failed for role %s in tenant %s: %s",
                role_id,
                subdomain,
                exc,
            )

        roles = await self.get_all(subdomain=subdomain)
        for r in roles:
            if r.id == role_id:
                return r
        return None

    async def get_all(self, *, subdomain: str) -> list[RoleRecord]:
        """Fetch all roles for a tenant. Checks Redis, queries DB on miss, then populates Redis."""
        list_cache_key = f"tenant:{subdomain}:roles"
        try:
            cached_list = await self._redis.get(list_cache_key)
            if cached_list:
                items = json.loads(cached_list)
                return [
                    RoleRecord(
                        id=UUID(item["id"]),
                        name=item["name"],
                        scope=item["scope"],
                        description=item.get("description"),
                        is_system=bool(item.get("is_system", False)),
                    )
                    for item in items
                ]
        except (RedisError, json.JSONDecodeError, KeyError) as exc:
            logger.warning(
                "Redis get_all failed for roles in tenant %s: %s",
                subdomain,
                exc,
            )

        result = await self._session.execute(select(Role))
        db_roles = result.scalars().all()

        records: list[RoleRecord] = []
        serialized_list = []
        for role in db_roles:
            role_name = (
                role.name.value if hasattr(role.name, "value") else str(role.name)
            )
            role_scope = (
                role.scope.value if hasattr(role.scope, "value") else str(role.scope)
            )
            record = RoleRecord(
                id=role.id,
                name=role_name,
                scope=role_scope,
                description=role.description,
                is_system=bool(role.is_system),
            )
            records.append(record)
            payload = {
                "id": str(record.id),
                "name": record.name,
                "scope": record.scope,
                "description": record.description,
                "is_system": record.is_system,
            }
            serialized_list.append(payload)

            try:
                await self._redis.setex(
                    f"tenant:{subdomain}:role:{role.id}",
                    CACHE_TTL_SECONDS,
                    json.dumps(payload),
                )
            except RedisError as exc:
                logger.warning("Failed to cache role %s: %s", role.id, exc)

        try:
            await self._redis.setex(
                list_cache_key,
                CACHE_TTL_SECONDS,
                json.dumps(serialized_list),
            )
        except RedisError as exc:
            logger.warning(
                "Failed to cache role list for tenant %s: %s", subdomain, exc
            )

        return records

    async def get_permissions_for_role(self, role_id: UUID) -> set[str]:
        """Load effective permission codes directly from <tenant>.role_permissions."""
        result = await self._session.execute(
            select(RolePermission.permission_code).where(
                RolePermission.role_id == role_id
            )
        )
        return {str(code) for code in result.scalars().all()}


class SqlAlchemyRolePermissionRepository:
    """SQLAlchemy adapter for public.permissions and <tenant>.role_permissions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_public_permissions(self) -> list[PermissionCatalogRecord]:
        result = await self._session.execute(
            select(PublicPermission).order_by(
                PublicPermission.module.asc(), PublicPermission.code.asc()
            )
        )
        return [
            PermissionCatalogRecord(
                code=p.code,
                module=p.module,
                description=p.description,
            )
            for p in result.scalars().all()
        ]

    async def get_existing_permission_codes(self, codes: list[str]) -> set[str]:
        if not codes:
            return set()
        result = await self._session.execute(
            select(PublicPermission.code).where(PublicPermission.code.in_(codes))
        )
        return {str(c) for c in result.scalars().all()}

    @staticmethod
    def _to_role_record(role: Role) -> RoleWithPermissionsRecord:
        role_name = role.name.value if hasattr(role.name, "value") else str(role.name)
        role_scope = (
            role.scope.value if hasattr(role.scope, "value") else str(role.scope)
        )
        perms = sorted(rp.permission_code for rp in role.role_permissions)
        return RoleWithPermissionsRecord(
            id=role.id,
            name=role_name,
            scope=role_scope,
            description=role.description,
            is_system=bool(role.is_system),
            permissions=perms,
        )

    async def list_roles_with_permissions(self) -> list[RoleWithPermissionsRecord]:
        result = await self._session.execute(
            select(Role)
            .options(selectinload(Role.role_permissions))
            .order_by(Role.name.asc())
        )
        return [self._to_role_record(r) for r in result.scalars().unique().all()]

    async def get_role_with_permissions(
        self, role_id: UUID
    ) -> RoleWithPermissionsRecord | None:
        result = await self._session.execute(
            select(Role)
            .options(selectinload(Role.role_permissions))
            .where(Role.id == role_id)
        )
        role = result.scalar_one_or_none()
        if role is None:
            return None
        return self._to_role_record(role)

    async def assign_permissions(self, role_id: UUID, codes: list[str]) -> None:
        if not codes:
            return
        stmt = (
            pg_insert(RolePermission)
            .values([{"role_id": role_id, "permission_code": code} for code in codes])
            .on_conflict_do_nothing(index_elements=["role_id", "permission_code"])
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def revoke_permission(self, role_id: UUID, permission_code: str) -> None:
        await self._session.execute(
            delete(RolePermission).where(
                RolePermission.role_id == role_id,
                RolePermission.permission_code == permission_code,
            )
        )
        await self._session.flush()

    async def replace_permissions(self, role_id: UUID, codes: list[str]) -> None:
        await self._session.execute(
            delete(RolePermission).where(RolePermission.role_id == role_id)
        )
        if codes:
            stmt = (
                pg_insert(RolePermission)
                .values(
                    [{"role_id": role_id, "permission_code": code} for code in codes]
                )
                .on_conflict_do_nothing(index_elements=["role_id", "permission_code"])
            )
            await self._session.execute(stmt)
        await self._session.flush()
