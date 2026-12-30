from uuid import UUID

from app.modules.identity.application.dtos import (
    PermissionCatalogDTO,
    RoleWithPermissionsDTO,
)
from app.modules.identity.application.errors import (
    InvalidPermissionCodeError,
    RoleNotFoundError,
    SystemAdminRoleProtectedError,
)
from app.modules.identity.domain.repository import (
    RolePermissionRepository,
    RoleWithPermissionsRecord,
)


def _to_dto(record: RoleWithPermissionsRecord) -> RoleWithPermissionsDTO:
    return RoleWithPermissionsDTO(
        id=record.id,
        name=record.name,
        scope=record.scope,
        description=record.description,
        is_system=record.is_system,
        permissions=list(record.permissions),
    )


async def _load_modifiable_role(
    repo: RolePermissionRepository, role_id: UUID
) -> RoleWithPermissionsRecord:
    role = await repo.get_role_with_permissions(role_id)
    if role is None:
        raise RoleNotFoundError(f"Role '{role_id}' was not found.")
    if role.name == "admin":
        raise SystemAdminRoleProtectedError(
            "Cannot modify permissions on the system admin role."
        )
    return role


async def _validate_permission_codes(
    repo: RolePermissionRepository, codes: list[str]
) -> list[str]:
    unique_codes = list(dict.fromkeys(c.strip() for c in codes if c.strip()))
    if not unique_codes:
        return []
    existing = await repo.get_existing_permission_codes(unique_codes)
    missing = [c for c in unique_codes if c not in existing]
    if missing:
        raise InvalidPermissionCodeError(
            f"Unknown permission code(s): {', '.join(missing)}"
        )
    return unique_codes


class ListPermissions:
    """List all master permissions from public.permissions."""

    def __init__(self, repo: RolePermissionRepository) -> None:
        self._repo = repo

    async def execute(self) -> list[PermissionCatalogDTO]:
        items = await self._repo.list_public_permissions()
        return [
            PermissionCatalogDTO(
                code=item.code,
                module=item.module,
                description=item.description,
            )
            for item in items
        ]


class ListRoles:
    """List all tenant roles with their assigned permission codes."""

    def __init__(self, repo: RolePermissionRepository) -> None:
        self._repo = repo

    async def execute(self) -> list[RoleWithPermissionsDTO]:
        roles = await self._repo.list_roles_with_permissions()
        return [_to_dto(r) for r in roles]


class GetRole:
    """Get a single tenant role with its assigned permission codes."""

    def __init__(self, repo: RolePermissionRepository) -> None:
        self._repo = repo

    async def execute(self, role_id: UUID) -> RoleWithPermissionsDTO:
        role = await self._repo.get_role_with_permissions(role_id)
        if role is None:
            raise RoleNotFoundError(f"Role '{role_id}' was not found.")
        return _to_dto(role)


class AssignRolePermissions:
    """Assign one or more permissions to a tenant role."""

    def __init__(self, repo: RolePermissionRepository) -> None:
        self._repo = repo

    async def execute(
        self, role_id: UUID, permission_codes: list[str]
    ) -> RoleWithPermissionsDTO:
        await _load_modifiable_role(self._repo, role_id)
        valid_codes = await _validate_permission_codes(self._repo, permission_codes)
        await self._repo.assign_permissions(role_id, valid_codes)
        updated = await self._repo.get_role_with_permissions(role_id)
        assert updated is not None
        return _to_dto(updated)


class RevokeRolePermission:
    """Revoke a single permission from a tenant role."""

    def __init__(self, repo: RolePermissionRepository) -> None:
        self._repo = repo

    async def execute(
        self, role_id: UUID, permission_code: str
    ) -> RoleWithPermissionsDTO:
        await _load_modifiable_role(self._repo, role_id)
        await self._repo.revoke_permission(role_id, permission_code.strip())
        updated = await self._repo.get_role_with_permissions(role_id)
        assert updated is not None
        return _to_dto(updated)


class ReplaceRolePermissions:
    """Atomically replace all permissions assigned to a tenant role."""

    def __init__(self, repo: RolePermissionRepository) -> None:
        self._repo = repo

    async def execute(
        self, role_id: UUID, permission_codes: list[str]
    ) -> RoleWithPermissionsDTO:
        await _load_modifiable_role(self._repo, role_id)
        valid_codes = await _validate_permission_codes(self._repo, permission_codes)
        await self._repo.replace_permissions(role_id, valid_codes)
        updated = await self._repo.get_role_with_permissions(role_id)
        assert updated is not None
        return _to_dto(updated)
