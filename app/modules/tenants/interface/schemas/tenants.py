from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DeleteTenantResponse(BaseModel):
    subdomain: str
    message: str = "Tenant and all associated assets deleted successfully."


class TenantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    subdomain: str
    schema_name: str
    custom_domain: str | None = None
    hosting_mode: str
    primary_color: str | None = None
    secondary_color: str | None = None
    logo_url: str | None = None
    status: str
    created_at: datetime
    updated_at: datetime
