from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class UnitTypeSummaryResponse(BaseModel):
    """Summary of a unit type nested inside an organisation unit response."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str = Field(..., examples=["Headquarters"])
    level: int = Field(..., examples=[1])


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
