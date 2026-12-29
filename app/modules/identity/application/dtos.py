from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.modules.identity.domain.models import OrganisationUnit, UnitType


class CreateOrganisationUnitInput(BaseModel):
    name: str
    unit_type_id: UUID
    parent_id: UUID | None = None
    slug: str | None = None


class CreateUnitTypeInput(BaseModel):
    name: str
    level: int
    capabilities: dict[str, Any] = Field(default_factory=dict)


class UpdateUnitTypeInput(BaseModel):
    name: str | None = None
    level: int | None = None
    capabilities: dict[str, Any] | None = None


@dataclass(frozen=True)
class UnitTypeSummaryDTO:
    id: UUID
    name: str
    level: int

    @classmethod
    def from_model(cls, unit_type: UnitType) -> "UnitTypeSummaryDTO":
        return cls(
            id=unit_type.id,
            name=unit_type.name,
            level=unit_type.level,
        )


@dataclass(frozen=True)
class OrganisationUnitDTO:
    id: UUID
    name: str
    slug: str
    path: str
    parent_id: UUID | None
    unit_type: UnitTypeSummaryDTO
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, unit: OrganisationUnit) -> "OrganisationUnitDTO":
        raw_slug = str(unit.slug) if unit.slug else ""
        api_slug = raw_slug.replace("_", "-")
        raw_path = str(unit.path) if unit.path else ""
        formatted_path = (
            f"/{raw_path.lstrip('/').replace('.', '/').replace('_', '-')}"
            if raw_path
            else "/"
        )
        return cls(
            id=unit.id,
            name=unit.name,
            slug=api_slug,
            path=formatted_path,
            parent_id=unit.parent_id,
            unit_type=UnitTypeSummaryDTO.from_model(unit.unit_type),
            created_at=unit.created_at,
            updated_at=unit.updated_at,
        )


@dataclass(frozen=True)
class OrganisationUnitDetailDTO:
    id: UUID
    name: str
    slug: str
    path: str
    parent_id: UUID | None
    unit_type: UnitTypeSummaryDTO

    @classmethod
    def from_model(cls, unit: OrganisationUnit) -> "OrganisationUnitDetailDTO":
        raw_slug = str(unit.slug) if unit.slug else ""
        api_slug = raw_slug.replace("_", "-")
        raw_path = str(unit.path) if unit.path else ""
        formatted_path = (
            f"/{raw_path.lstrip('/').replace('.', '/').replace('_', '-')}"
            if raw_path
            else "/"
        )
        return cls(
            id=unit.id,
            name=unit.name,
            slug=api_slug,
            path=formatted_path,
            parent_id=unit.parent_id,
            unit_type=UnitTypeSummaryDTO.from_model(unit.unit_type),
        )


@dataclass(frozen=True)
class DeleteOrganisationUnitResult:
    id: UUID
    name: str
    deleted_unit_type_id: UUID | None
    message: str


@dataclass(frozen=True)
class UnitTypeDTO:
    id: UUID
    name: str
    level: int
    capabilities: dict[str, Any]

    @classmethod
    def from_model(cls, unit_type: UnitType) -> "UnitTypeDTO":
        return cls(
            id=unit_type.id,
            name=unit_type.name,
            level=unit_type.level,
            capabilities=dict(unit_type.capabilities)
            if isinstance(unit_type.capabilities, dict)
            else {},
        )


class TenantLoginRequest(BaseModel):
    email: str
    password: str


class TenantRefreshRequest(BaseModel):
    family_id: UUID
    count: int
    refresh_token: str


class TenantLogoutRequest(BaseModel):
    family_id: UUID


@dataclass(frozen=True)
class TenantUserProfile:
    id: UUID
    name: str
    email: str
    role: str
    organisation_unit_id: UUID | None
    status: str
    is_admin: bool = False
    permissions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TenantLoginResult:
    user: TenantUserProfile
    access_token: str
    refresh_token: str
    family_id: UUID
    current_generation: int
    expires_in: int


@dataclass(frozen=True)
class TenantRefreshResult:
    access_token: str
    refresh_token: str
    family_id: UUID
    current_generation: int
    expires_in: int
    permissions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IdPDetailDTO:
    id: UUID
    name: str
    type: str
    settings: dict[str, Any]
    auto_login_enabled: bool
    is_active: bool
    enforce_sso: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class OIDCSettingsInput:
    issuer_url: str
    client_id: str
    client_secret: str | None = None
    scopes: str = "openid profile email"
    groups_claim: str = "groups"


@dataclass(frozen=True)
class CreateIdentityProviderInput:
    name: str
    type: str
    settings: OIDCSettingsInput
    auto_login_enabled: bool = False
    is_active: bool = True
    enforce_sso: bool = False


@dataclass(frozen=True)
class OIDCTestResult:
    valid: bool
    issuer: str | None = None
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    jwks_uri: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class UpdateIdentityProviderInput:
    name: str | None = None
    settings: OIDCSettingsInput | None = None
    auto_login_enabled: bool | None = None
    is_active: bool | None = None
    enforce_sso: bool | None = None


@dataclass(frozen=True)
class DeleteIdentityProviderResult:
    id: UUID
    name: str
    message: str


@dataclass(frozen=True)
class PublicSSOProviderDTO:
    id: UUID
    name: str
    type: str
    auto_login_enabled: bool
    enforce_sso: bool


@dataclass(frozen=True)
class OIDCUserClaimsDTO:
    idp_id: UUID
    tenant_slug: str
    sub: str
    email: str
    name: str
    groups: list[str]


@dataclass(frozen=True)
class OIDCExchangeResult:
    login_result: TenantLoginResult
    onboarding_required: bool


@dataclass(frozen=True)
class CompleteOnboardingResult:
    organisation_unit_id: UUID
    onboarding_required: bool = False


@dataclass(frozen=True)
class CurrentUserContext:
    user_id: UUID
    email: str
    name: str
    role_name: str
    organisation_unit_id: UUID | None
    onboarding_required: bool
    status: str
    permissions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PermissionCatalogDTO:
    code: str
    module: str
    description: str


@dataclass(frozen=True)
class RoleWithPermissionsDTO:
    id: UUID
    name: str
    scope: str
    description: str | None
    is_system: bool
    permissions: list[str]
