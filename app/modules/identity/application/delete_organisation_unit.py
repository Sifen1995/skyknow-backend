import uuid
from uuid import UUID

from app.modules.identity.application.dtos import DeleteOrganisationUnitResult
from app.modules.identity.application.errors import (
    OrganisationUnitHasChildrenError,
    OrganisationUnitHasUsersError,
    OrganisationUnitNotFoundError,
    UnitTypeInUseError,
)
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import AuditLog
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


class DeleteOrganisationUnit:
    """Use case to delete an organisation unit and its attached unit type."""

    def __init__(
        self,
        unit_repository: OrganisationUnitRepository,
        audit_repository: AuditLogRepository,
    ) -> None:
        self._unit_repo = unit_repository
        self._audit_repo = audit_repository

    async def execute(
        self,
        unit_id: UUID,
        *,
        actor_admin_id: UUID,
    ) -> DeleteOrganisationUnitResult:
        # 1. Fetch organisation unit
        unit = await self._unit_repo.get_by_id(unit_id)
        if unit is None:
            raise OrganisationUnitNotFoundError(
                f"Organisation unit with id '{unit_id}' was not found"
            )

        # 2. Check for child organisation units
        if await self._unit_repo.has_children(unit.id):
            raise OrganisationUnitHasChildrenError(
                f"Cannot delete organisation unit '{unit.name}' because it has subordinate child units"
            )

        # 3. Check for assigned users
        if await self._unit_repo.has_users(unit.id):
            raise OrganisationUnitHasUsersError(
                f"Cannot delete organisation unit '{unit.name}' because users are currently assigned to it"
            )

        # 4. Check attached unit type
        unit_type = await self._unit_repo.get_unit_type_by_id(unit.unit_type_id)
        deleted_unit_type_id: UUID | None = None

        if unit_type is not None:
            units_using_type = await self._unit_repo.count_units_with_unit_type(
                unit_type.id
            )
            if units_using_type > 1:
                raise UnitTypeInUseError(
                    f"Cannot delete attached unit type '{unit_type.name}' because it is in use by "
                    f"{units_using_type - 1} other organisation unit(s)"
                )
            deleted_unit_type_id = unit_type.id

        # 5. Delete organisation unit
        unit_name = unit.name
        unit_slug = str(unit.slug)
        unit_path = str(unit.path)
        unit_type_id = unit.unit_type_id

        await self._unit_repo.delete_unit(unit)

        # 6. Delete attached unit type
        if unit_type is not None:
            await self._unit_repo.delete_unit_type(unit_type)

        # 7. Audit log entries
        unit_audit = AuditLog(
            id=uuid.uuid4(),
            tenant_admin_id=actor_admin_id,
            action=AuditAction.DELETE,
            target_type=AuditTargetType.ORGANISATION_UNIT,
            target_id=unit_id,
            audit_metadata={
                "name": unit_name,
                "slug": unit_slug,
                "path": unit_path,
                "unit_type_id": str(unit_type_id),
            },
        )
        await self._audit_repo.log(unit_audit)

        if unit_type is not None:
            unit_type_audit = AuditLog(
                id=uuid.uuid4(),
                tenant_admin_id=actor_admin_id,
                action=AuditAction.DELETE,
                target_type=AuditTargetType.UNIT_TYPE,
                target_id=unit_type.id,
                audit_metadata={
                    "name": unit_type.name,
                    "level": unit_type.level,
                    "deleted_with_org_unit_id": str(unit_id),
                },
            )
            await self._audit_repo.log(unit_type_audit)

        unit_type_str = (
            f" and attached unit type '{unit_type.name}'" if unit_type else ""
        )
        return DeleteOrganisationUnitResult(
            id=unit_id,
            name=unit_name,
            deleted_unit_type_id=deleted_unit_type_id,
            message=f"Organisation unit '{unit_name}'{unit_type_str} successfully deleted.",
        )
