from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class OIDCSettingsIn(BaseModel):
    issuer_url: HttpUrl
    client_id: str = Field(..., min_length=1, max_length=255)
    client_secret: str | None = Field(default=None, min_length=1)
    scopes: str = Field(default="openid profile email", max_length=255)
    groups_claim: str = Field(default="groups", max_length=100)


class OIDCSettingsOut(BaseModel):
    issuer_url: str
    client_id: str
    has_client_secret: bool
    scopes: str
    groups_claim: str


class IdPCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    type: Literal["oidc"] = "oidc"
    settings: OIDCSettingsIn
    auto_login_enabled: bool = False
    is_active: bool = True
    enforce_sso: bool = False


class IdPUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    settings: OIDCSettingsIn | None = None
    auto_login_enabled: bool | None = None
    is_active: bool | None = None
    enforce_sso: bool | None = None


class IdPResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    type: str
    settings: OIDCSettingsOut | dict[str, Any]
    auto_login_enabled: bool
    is_active: bool
    enforce_sso: bool
    created_at: datetime
    updated_at: datetime


class OIDCTestRequest(BaseModel):
    issuer_url: HttpUrl


class OIDCTestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    valid: bool
    issuer: str | None = None
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    jwks_uri: str | None = None
    error: str | None = None


class DeleteIdPResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    message: str = "Identity provider successfully deleted."


class PublicSSOProviderResponse(BaseModel):
    """Public metadata for an active identity provider (no secrets or internal settings)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    type: str
    auto_login_enabled: bool
    enforce_sso: bool


class OIDCUserClaims(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    idp_id: UUID
    tenant_slug: str
    sub: str
    email: str
    name: str
    groups: list[str] = []
