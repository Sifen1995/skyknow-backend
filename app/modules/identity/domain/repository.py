from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.identity.domain.models import (
    AuditLog,
    OrganisationUnit,
    UnitType,
    User,
    UserIdentity,
)


@dataclass(frozen=True)
class RoleRecord:
    id: UUID
    name: str
    scope: str
    description: str | None = None


@dataclass(frozen=True)
class TenantRefreshTokenRecord:
    user_id: UUID
    family_id: UUID
    current_generation: int
    secret_hash: str
    expires_at: datetime
    revoked_at: datetime | None


class TenantUserRepository(Protocol):
    """Port for user accounts within a tenant schema."""

    async def get_by_email(self, email: str) -> User | None:
        """Fetch a user by email in the active tenant schema."""
        ...

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Fetch a user by ID in the active tenant schema."""
        ...

    async def update_last_login(self, user: User, timestamp: datetime) -> None:
        """Update last_login_at timestamp for a user (HOT update)."""
        ...


class TenantIdentityRepository(Protocol):
    """Port for credentials and identity provider links."""

    async def get_standalone_identity(self, user_id: UUID) -> UserIdentity | None:
        """Fetch local credentials (password hash) for a user."""
        ...

    async def get_identity_by_provider(
        self, identity_provider_id: UUID, provider_user_id: str
    ) -> UserIdentity | None:
        """Fetch user identity link by identity provider."""
        ...


class TenantRefreshTokenRepository(Protocol):
    """Port for rotating refresh tokens within a tenant schema."""

    async def store_refresh_token(
        self,
        *,
        family_id: UUID,
        user_id: UUID,
        secret_hash: str,
        expires_at: datetime,
    ) -> None:
        """Store a new refresh token family for a user."""
        ...

    async def get_refresh_token(
        self, family_id: UUID
    ) -> TenantRefreshTokenRecord | None:
        """Fetch a refresh token record by family ID."""
        ...

    async def rotate_refresh_token(
        self,
        *,
        family_id: UUID,
        new_secret_hash: str,
        new_expires_at: datetime,
    ) -> int:
        """Rotate token secret and increment generation counter."""
        ...

    async def revoke_refresh_token(self, family_id: UUID) -> None:
        """Revoke a token family."""
        ...

    async def revoke_all_for_user(self, user_id: UUID) -> None:
        """Revoke all active token families for a user."""
        ...


class TenantRoleRepository(Protocol):
    """Port for role caching and querying within a tenant schema."""

    async def get_by_id(self, role_id: UUID, *, subdomain: str) -> RoleRecord | None:
        """Fetch a role by ID, checking Redis cache first and falling back to DB."""
        ...

    async def get_all(self, *, subdomain: str) -> list[RoleRecord]:
        """Fetch all roles for a tenant, caching them in Redis."""
        ...


class OrganisationUnitRepository(Protocol):
    """Port for organisation unit and unit type querying/persistence."""

    async def get_by_id(self, unit_id: UUID) -> OrganisationUnit | None:
        """Fetch an organisation unit by its UUID."""
        ...

    async def get_by_path(self, path: str) -> OrganisationUnit | None:
        """Fetch an organisation unit by its ltree path."""
        ...

    async def get_unit_type_by_id(self, unit_type_id: UUID) -> UnitType | None:
        """Fetch a unit type by its UUID."""
        ...

    async def get_unit_type_by_name(self, name: str) -> UnitType | None:
        """Fetch a unit type by its unique name."""
        ...

    async def list_unit_types(self) -> list[UnitType]:
        """Fetch all unit types in the tenant schema."""
        ...

    async def create_unit_type(self, unit_type: UnitType) -> UnitType:
        """Persist a new unit type."""
        ...

    async def update_unit_type(self, unit_type: UnitType) -> UnitType:
        """Update an existing unit type."""
        ...

    async def create(self, unit: OrganisationUnit) -> OrganisationUnit:
        """Persist a new organisation unit."""
        ...

    async def list_all(self) -> list[OrganisationUnit]:
        """Fetch all organisation units in the tenant schema."""
        ...

    async def has_children(self, unit_id: UUID) -> bool:
        """Check if an organisation unit has subordinate child units."""
        ...

    async def has_users(self, unit_id: UUID) -> bool:
        """Check if any users are assigned to this organisation unit."""
        ...

    async def count_units_with_unit_type(self, unit_type_id: UUID) -> int:
        """Count how many organisation units reference a specific unit type."""
        ...

    async def delete_unit(self, unit: OrganisationUnit) -> None:
        """Delete an organisation unit from the tenant schema."""
        ...

    async def delete_unit_type(self, unit_type: UnitType) -> None:
        """Delete a unit type from the tenant schema."""
        ...


class AuditLogRepository(Protocol):
    """Port for persisting tenant audit logs."""

    async def log(self, entry: AuditLog) -> AuditLog:
        """Persist an audit log entry."""
        ...
