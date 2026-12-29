import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AdminUserCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    email: str = Field(min_length=3, max_length=255)
    organisation_unit_id: UUID
    role_id: UUID
    password: str | None = Field(
        default=None,
        min_length=8,
        max_length=128,
        description=(
            "Required for standalone email/password login (min 8 chars). "
            "May be omitted when an active SSO identity provider is configured."
        ),
    )

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name must not be blank.")
        return cleaned

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.fullmatch(cleaned):
            raise ValueError("Invalid email address.")
        return cleaned


class UserRoleUpdateRequest(BaseModel):
    role_id: UUID
    organisation_unit_id: UUID | None = None


class AdminUserItem(BaseModel):
    id: UUID
    email: str
    full_name: str
    is_active: bool
    status: str
    onboarding_required: bool
    created_at: datetime
    role_id: UUID | None = None
    role_name: str | None = None
    organisation_unit_id: UUID | None = None
    organisation_unit_name: str | None = None
    organisation_unit_path: str | None = None


class AdminUserListResponse(BaseModel):
    items: list[AdminUserItem]
    total: int
    page: int
    page_size: int
