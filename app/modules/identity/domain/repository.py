from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from app.modules.identity.domain.models import (
    AuditLog,
    IdentityProvider,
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
    is_system: bool = False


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

    async def complete_onboarding(
        self, user_id: UUID, organisation_unit_id: UUID, updated_at: datetime
    ) -> None:
        """Assign organisation_unit_id and clear onboarding_required for a user."""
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

    async def get_permissions_for_role(self, role_id: UUID) -> set[str]:
        """Fetch effective permission codes assigned to role_id in the tenant schema."""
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


class IdentityProviderRepository(Protocol):
    """Port for querying and managing identity providers within a tenant schema."""

    async def list_all(self) -> list[IdentityProvider]:
        """Fetch all identity providers in the active tenant schema."""
        ...

    async def list_active(self) -> list[IdentityProvider]:
        """Fetch all active identity providers in the active tenant schema."""
        ...

    async def get_by_id(self, idp_id: UUID) -> IdentityProvider | None:
        """Fetch an identity provider by UUID in the active tenant schema."""
        ...

    async def get_by_name(self, name: str) -> IdentityProvider | None:
        """Fetch an identity provider by name in the active tenant schema."""
        ...

    async def get_active_autologin(self) -> IdentityProvider | None:
        """Fetch the active identity provider with auto_login_enabled=True, if any."""
        ...

    async def disable_all_autologin(self, *, exclude_id: UUID | None = None) -> None:
        """Disable auto_login_enabled on any existing identity providers."""
        ...

    async def create(self, provider: IdentityProvider) -> IdentityProvider:
        """Persist a new identity provider in the active tenant schema."""
        ...

    async def update(self, provider: IdentityProvider) -> IdentityProvider:
        """Persist changes to an existing identity provider."""
        ...

    async def has_user_identities(self, idp_id: UUID) -> bool:
        """Check whether any user_identities rows reference this identity provider."""
        ...

    async def delete(self, provider: IdentityProvider) -> None:
        """Delete an identity provider from the active tenant schema."""
        ...


class OIDCDiscoveryFetchError(Exception):
    """Raised when fetching or parsing the OIDC discovery document fails."""


class OIDCDiscoveryClient(Protocol):
    """Port for fetching OIDC discovery metadata from an external IdP."""

    async def fetch_configuration(self, issuer_url: str) -> dict[str, Any]:
        """Fetch /.well-known/openid-configuration JSON from issuer_url."""
        ...


@dataclass(frozen=True)
class OIDCStateRecord:
    tenant_slug: str
    idp_id: UUID
    nonce: str


class OIDCStateStore(Protocol):
    """Port for storing and consuming short-lived OIDC state and nonce records."""

    async def save_state(
        self,
        *,
        state: str,
        tenant_slug: str,
        idp_id: UUID,
        nonce: str,
        ttl_seconds: int = 600,
    ) -> None:
        """Persist OIDC state payload with a short expiration TTL."""
        ...

    async def consume_state(self, state: str) -> OIDCStateRecord | None:
        """Look up and immediately delete OIDC state (one-time use)."""
        ...


class OIDCTokenExchangeError(Exception):
    """Raised when exchanging an OIDC authorization code for tokens fails."""


class OIDCTokenClient(Protocol):
    """Port for exchanging an OIDC authorization code at the IdP token_endpoint."""

    async def exchange_code(
        self,
        *,
        token_endpoint: str,
        code: str,
        redirect_uri: str,
        client_id: str,
        client_secret: str | None = None,
    ) -> dict[str, Any]:
        """Exchange authorization code for token payload containing id_token."""
        ...


class OIDCIdTokenVerificationError(Exception):
    """Raised when OIDC ID token signature or claim verification fails."""


class OIDCIdTokenVerifier(Protocol):
    """Port for verifying OIDC ID token signatures and claims against JWKS."""

    async def verify_id_token(
        self,
        *,
        id_token: str,
        jwks_uri: str,
        issuer: str,
        client_id: str,
        nonce: str,
    ) -> dict[str, Any]:
        """Verify ID token signature and claims, returning decoded claims."""
        ...


class TenantSchemaSwitcher(Protocol):
    """Port for resolving a tenant slug and activating its PostgreSQL schema."""

    async def activate_tenant_schema(self, tenant_slug: str) -> None:
        """Verify tenant is active and switch DB search_path to its schema."""
        ...


@dataclass(frozen=True)
class OIDCExchangeRecord:
    user_id: UUID
    tenant_slug: str
    onboarding_required: bool


class OIDCExchangeStore(Protocol):
    """Port for storing and consuming short-lived one-time OIDC exchange codes."""

    async def save_exchange_code(
        self,
        *,
        code: str,
        user_id: UUID,
        tenant_slug: str,
        onboarding_required: bool,
        ttl_seconds: int = 60,
    ) -> None:
        """Persist one-time OIDC exchange payload with a short expiration TTL."""
        ...

    async def consume_exchange_code(self, code: str) -> OIDCExchangeRecord | None:
        """Look up and immediately delete OIDC exchange code (one-time use)."""
        ...


class OIDCProvisioningPort(Protocol):
    """Port for group mapping resolution and atomic JIT user provisioning."""

    async def resolve_group_mapping(
        self, idp_id: UUID, external_groups: list[str]
    ) -> tuple[UUID | None, UUID | None]:
        """Resolve highest-priority organisation_unit_id and role_id from external groups."""
        ...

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
        """Atomically link or JIT-provision a tenant user from verified OIDC claims."""
        ...


class OrgUnitScopePort(Protocol):
    """Port for tree-aware org unit scope resolution and unit-type capability checks."""

    async def get_accessible_org_unit_ids(
        self, role_name: str, user_org_unit_id: UUID | None
    ) -> set[UUID] | None:
        """Return None for tenant-wide access, or the allowed org unit IDs in the subtree."""
        ...

    async def check_unit_type_capability(
        self, target_org_unit_id: UUID, required_capability: str
    ) -> bool:
        """Return whether the target org unit's unit_type enables required_capability."""
        ...


@dataclass(frozen=True)
class PermissionCatalogRecord:
    code: str
    module: str
    description: str


@dataclass(frozen=True)
class RoleWithPermissionsRecord:
    id: UUID
    name: str
    scope: str
    description: str | None
    is_system: bool
    permissions: list[str]


class RolePermissionRepository(Protocol):
    """Port for reading public.permissions and managing tenant role_permissions."""

    async def list_public_permissions(self) -> list[PermissionCatalogRecord]:
        """List all master permissions from public.permissions."""
        ...

    async def get_existing_permission_codes(self, codes: list[str]) -> set[str]:
        """Return the subset of codes that exist in public.permissions."""
        ...

    async def list_roles_with_permissions(self) -> list[RoleWithPermissionsRecord]:
        """List all tenant roles along with their assigned permission codes."""
        ...

    async def get_role_with_permissions(
        self, role_id: UUID
    ) -> RoleWithPermissionsRecord | None:
        """Fetch a single tenant role along with its assigned permission codes."""
        ...

    async def assign_permissions(self, role_id: UUID, codes: list[str]) -> None:
        """Insert permission codes for a role (ON CONFLICT DO NOTHING)."""
        ...

    async def revoke_permission(self, role_id: UUID, permission_code: str) -> None:
        """Remove a single permission code from a role."""
        ...

    async def replace_permissions(self, role_id: UUID, codes: list[str]) -> None:
        """Atomically replace all permission codes assigned to a role."""
        ...
