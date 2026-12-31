from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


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
    organisation_unit_id: UUID | None
    status: str
    is_admin: bool = False
    permissions: list[str] = Field(default_factory=list)


class TenantLoginResponse(BaseModel):
    """Response payload for successful tenant admin login."""

    access_token: str
    refresh_token: str
    family_id: UUID
    current_generation: int
    token_type: str = "bearer"
    expires_in: int
    permissions: list[str] = Field(default_factory=list)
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
    permissions: list[str] = Field(default_factory=list)


class TenantLogoutRequestBody(BaseModel):
    """Payload for invalidating a tenant refresh token family."""

    family_id: UUID


class TenantLogoutResponse(BaseModel):
    """Response payload for tenant logout."""

    message: str = "Successfully logged out"


class OIDCExchangeRequestBody(BaseModel):
    """Payload for exchanging a one-time OIDC exchange code for session tokens."""

    code: str = Field(..., min_length=1, description="One-time OIDC exchange code")


class OIDCExchangeResponse(TenantLoginResponse):
    """Response payload for successful OIDC code exchange (matches standalone login + onboarding_required)."""

    onboarding_required: bool


class OnboardingRequestBody(BaseModel):
    """Payload for one-time department onboarding."""

    organisation_unit_id: UUID


class OnboardingResponse(BaseModel):
    """Response payload after completing one-time onboarding."""

    organisation_unit_id: UUID
    onboarding_required: bool = False
    message: str = "Onboarding completed successfully"


class ValidateInviteRequest(BaseModel):
    """Payload for validating a tenant admin invitation token."""

    token: str = Field(..., min_length=1, max_length=256)


class ValidateInviteResponse(BaseModel):
    """Response payload for a valid, unused, unexpired invitation token."""

    valid: bool = True
    email: str
    full_name: str
    expires_at: datetime


class AcceptInviteRequest(BaseModel):
    """Payload for accepting an invitation and setting the initial password."""

    token: str = Field(..., min_length=1, max_length=256)
    password: str = Field(..., min_length=12, max_length=128)


class AcceptInviteResponse(BaseModel):
    """Response payload after activating an invited admin account."""

    activated: bool = True
    email: str
    message: str = "Account activated successfully."
