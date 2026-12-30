from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PermissionCatalogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    module: str
    description: str


class RoleWithPermissionsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    scope: str
    description: str | None = None
    is_system: bool
    permissions: list[str] = []


class RolePermissionsUpdateRequest(BaseModel):
    permission_codes: list[str] = Field(default_factory=list)
