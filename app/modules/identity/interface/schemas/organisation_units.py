from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.identity.interface.schemas.unit_types import UnitTypeSummaryResponse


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
