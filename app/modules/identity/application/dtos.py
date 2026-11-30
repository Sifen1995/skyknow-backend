from dataclasses import dataclass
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
    organisation_unit_id: UUID
    status: str
    is_admin: bool = False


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
