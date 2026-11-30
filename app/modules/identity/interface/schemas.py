from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TenantLoginRequestBody(BaseModel):
    """Payload for tenant admin authentication."""

    email: str = Field(
        ...,
        min_length=3,
        description="Tenant administrator email address",
        examples=["admin@acme.com"],
    )
    password: str = Field(..., min_length=1, description="Password for authentication")


class TenantUserProfileResponse(BaseModel):
    """User profile details for identity response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    email: str
    role: str
    organisation_unit_id: UUID
    status: str
    is_admin: bool = False


class TenantLoginResponse(BaseModel):
    """Response payload for successful tenant admin login."""

    access_token: str
    refresh_token: str
    family_id: UUID
    current_generation: int
    token_type: str = "bearer"
    expires_in: int
    user: TenantUserProfileResponse


class TenantRefreshRequestBody(BaseModel):
    """Payload for rotating a tenant refresh token."""

    family_id: UUID
    count: int = Field(..., ge=1, description="Current generation counter")
    refresh_token: str = Field(
        ..., min_length=1, description="Current raw refresh token"
    )


class TenantRefreshResponse(BaseModel):
    """Response payload for successful tenant token refresh."""

    access_token: str
    refresh_token: str
    family_id: UUID
    current_generation: int
    token_type: str = "bearer"
    expires_in: int


class TenantLogoutRequestBody(BaseModel):
    """Payload for invalidating a tenant refresh token family."""

    family_id: UUID


class TenantLogoutResponse(BaseModel):
    """Response payload for tenant logout."""

    message: str = "Successfully logged out"


class CreateOrganisationUnitRequest(BaseModel):
    """Payload for creating a new organisation unit within a tenant."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=150,
        description="Name of the organisation unit",
        examples=["Retail Banking Division"],
    )
    unit_type_id: UUID = Field(
        ...,
        description="UUID of the unit type defining hierarchy level and capabilities",
    )
    parent_id: UUID | None = Field(
        None,
        description="UUID of the parent organisation unit (null for root unit)",
    )
    slug: str | None = Field(
        None,
        max_length=64,
        description="Optional URL/path identifier. Defaults to slugified name if omitted.",
        examples=["retail_banking"],
    )

    @field_validator("parent_id", mode="before")
    @classmethod
    def coerce_empty_parent_id(cls, v: Any) -> Any:
        if v == "" or v is None:
            return None
        return v


class UnitTypeSummaryResponse(BaseModel):
    """Summary of a unit type nested inside an organisation unit response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str = Field(..., examples=["Headquarters"])
    level: int = Field(..., examples=[1])


class OrganisationUnitResponse(BaseModel):
    """Response payload for an organisation unit."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    path: str
    parent_id: UUID | None
    unit_type: UnitTypeSummaryResponse
    created_at: datetime
    updated_at: datetime


class DeleteOrganisationUnitResponse(BaseModel):
    """Response payload for successfully deleting an organisation unit and attached unit type."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    deleted_unit_type_id: UUID | None = None
    message: str = "Organisation unit and attached unit type successfully deleted."


class OrganisationUnitDetailResponse(BaseModel):
    """Detailed response payload for an organisation unit including nested unit type."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str = Field(..., examples=["Headquarters"])
    slug: str = Field(..., examples=["headquarters"])
    path: str = Field(..., examples=["/headquarters"])
    parent_id: UUID | None = Field(None, examples=[None])
    unit_type: UnitTypeSummaryResponse


class CreateUnitTypeRequest(BaseModel):
    """Payload for creating a new organizational unit type within a tenant."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Name of the unit type (e.g. 'Division', 'Branch', 'Department', 'Team')",
        examples=["Division"],
    )
    level: int = Field(
        ...,
        ge=0,
        le=32767,
        description="Hierarchy level (0 for top-level/headquarters, increasing with depth)",
        examples=[1],
    )
    capabilities: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional capability configuration or restrictions for this unit type",
        examples=[{"can_have_divisions": True}],
    )


class UpdateUnitTypeRequest(BaseModel):
    """Payload for updating an organizational unit type (partial update)."""

    name: str | None = Field(
        None,
        min_length=1,
        max_length=100,
        description="Updated name of the unit type",
        examples=["Division"],
    )
    level: int | None = Field(
        None,
        ge=0,
        le=32767,
        description="Updated hierarchy level (0 for top-level/headquarters, increasing with depth)",
        examples=[1],
    )
    capabilities: dict[str, Any] | None = Field(
        None,
        description="Updated capability configuration or restrictions for this unit type",
        examples=[{"can_have_divisions": True}],
    )


class UnitTypeResponse(BaseModel):
    """Response payload for an organizational unit type."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str = Field(..., examples=["Headquarters", "Division"])
    level: int = Field(..., examples=[0, 1])
    capabilities: dict[str, Any] = Field(
        default_factory=dict,
        description="Feature flags and hierarchical constraints for this unit type.",
        examples=[{"can_have_divisions": True}],
    )
