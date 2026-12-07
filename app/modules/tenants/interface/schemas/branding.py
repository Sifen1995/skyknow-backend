from pydantic import BaseModel, ConfigDict, Field


class TenantBrandingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    subdomain: str
    custom_domain: str | None
    primary_color: str | None
    secondary_color: str | None = None
    logo_url: str | None


class UpdateTenantBrandingRequest(BaseModel):
    """Payload for tenant admin to update branding colors."""

    primary_color: str | None = Field(
        default=None,
        pattern=r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$",
        description="Primary brand color in hex format (e.g. #1E40AF).",
        examples=["#1E40AF"],
    )
    secondary_color: str | None = Field(
        default=None,
        pattern=r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$",
        description="Secondary brand color in hex format (e.g. #F59E0B).",
        examples=["#F59E0B"],
    )


class UploadTenantLogoResponse(BaseModel):
    subdomain: str
    logo_url: str
    message: str = "Tenant logo uploaded successfully."
