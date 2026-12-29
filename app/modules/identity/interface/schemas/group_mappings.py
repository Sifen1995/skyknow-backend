from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


class GroupMappingCreate(BaseModel):
    identity_provider_id: UUID
    external_group_key: str = Field(min_length=1, max_length=255)
    organisation_unit_id: UUID | None = None
    role_id: UUID | None = None
    priority: int = Field(default=100, ge=1, le=32767)

    @field_validator("external_group_key")
    @classmethod
    def _strip_external_group_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("external_group_key must not be blank.")
        return cleaned

    @model_validator(mode="after")
    def _validate_target_present(self) -> "GroupMappingCreate":
        if self.organisation_unit_id is None and self.role_id is None:
            raise ValueError(
                "At least one of organisation_unit_id or role_id must be provided."
            )
        return self


class GroupMappingUpdate(BaseModel):
    identity_provider_id: UUID | None = None
    external_group_key: str | None = Field(default=None, min_length=1, max_length=255)
    organisation_unit_id: UUID | None = None
    role_id: UUID | None = None
    priority: int | None = Field(default=None, ge=1, le=32767)

    @field_validator("external_group_key")
    @classmethod
    def _strip_external_group_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("external_group_key must not be blank.")
        return cleaned


class GroupMappingResponse(BaseModel):
    id: UUID
    identity_provider_id: UUID
    provider_name: str | None = None
    external_group_key: str
    organisation_unit_id: UUID | None = None
    organisation_unit_name: str | None = None
    organisation_unit_path: str | None = None
    role_id: UUID | None = None
    role_name: str | None = None
    priority: int
    created_at: datetime
