import uuid
from typing import Any
from uuid import UUID

from app.modules.identity.application.dtos import (
    CreateUnitTypeInput,
    UnitTypeDTO,
    UpdateUnitTypeInput,
)
from app.modules.identity.application.errors import (
    UnitTypeAlreadyExistsError,
    UnitTypeNotFoundError,
)
from app.modules.identity.application.validations.unit_type import (
    validate_create_unit_type_input,
    validate_update_unit_type_input,
)
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import AuditLog, UnitType
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


class ListUnitTypes:
    """Use case to retrieve all organizational unit types."""

    def __init__(self, unit_repository: OrganisationUnitRepository) -> None:
        self._unit_repo = unit_repository

    async def execute(self) -> list[UnitTypeDTO]:
        unit_types = await self._unit_repo.list_unit_types()
        return [UnitTypeDTO.from_model(ut) for ut in unit_types]


class CreateUnitType:
    """Use case to create an organizational unit type and record an audit log entry."""

    def __init__(
        self,
        unit_repository: OrganisationUnitRepository,
        audit_repository: AuditLogRepository,
    ) -> None:
        self._unit_repo = unit_repository
        self._audit_repo = audit_repository

    async def execute(
        self,
        input_data: CreateUnitTypeInput,
        *,
        actor_admin_id: UUID,
    ) -> UnitTypeDTO:
        validated_input = validate_create_unit_type_input(input_data)

        existing = await self._unit_repo.get_unit_type_by_name(validated_input.name)
        if existing is not None:
            raise UnitTypeAlreadyExistsError(
                f"A unit type with name '{validated_input.name}' already exists"
            )

        unit_type = UnitType(
            id=uuid.uuid4(),
            name=validated_input.name,
            level=validated_input.level,
            capabilities=validated_input.capabilities,
        )
        created_unit_type = await self._unit_repo.create_unit_type(unit_type)

        audit_entry = AuditLog(
            id=uuid.uuid4(),
            tenant_admin_id=actor_admin_id,
            action=AuditAction.CREATE,
            target_type=AuditTargetType.UNIT_TYPE,
            target_id=created_unit_type.id,
            audit_metadata={
                "name": created_unit_type.name,
                "level": created_unit_type.level,
                "capabilities": created_unit_type.capabilities,
            },
        )
        await self._audit_repo.log(audit_entry)

        return UnitTypeDTO.from_model(created_unit_type)


class UpdateUnitType:
    """Use case to partially update an organizational unit type and record an audit log."""

    def __init__(
        self,
        unit_repository: OrganisationUnitRepository,
        audit_repository: AuditLogRepository,
    ) -> None:
        self._unit_repo = unit_repository
        self._audit_repo = audit_repository

    async def execute(
        self,
        unit_type_id: UUID,
        input_data: UpdateUnitTypeInput,
        *,
        actor_admin_id: UUID,
    ) -> UnitTypeDTO:
        unit_type = await self._unit_repo.get_unit_type_by_id(unit_type_id)
        if unit_type is None:
            raise UnitTypeNotFoundError(
                f"Unit type with id '{unit_type_id}' does not exist"
            )

        validated = validate_update_unit_type_input(input_data)

        if (
            validated.name is not None
            and validated.name.lower() != unit_type.name.lower()
        ):
            existing = await self._unit_repo.get_unit_type_by_name(validated.name)
            if existing is not None and existing.id != unit_type.id:
                raise UnitTypeAlreadyExistsError(
                    f"A unit type with name '{validated.name}' already exists"
                )

        changed_fields: dict[str, Any] = {}
        previous_state: dict[str, Any] = {}

        if validated.name is not None and validated.name != unit_type.name:
            previous_state["name"] = unit_type.name
            unit_type.name = validated.name
            changed_fields["name"] = validated.name

        if validated.level is not None and validated.level != unit_type.level:
            previous_state["level"] = unit_type.level
            unit_type.level = validated.level
            changed_fields["level"] = validated.level

        if (
            validated.capabilities is not None
            and validated.capabilities != unit_type.capabilities
        ):
            previous_state["capabilities"] = unit_type.capabilities
            unit_type.capabilities = validated.capabilities
            changed_fields["capabilities"] = validated.capabilities

        if changed_fields:
            await self._unit_repo.update_unit_type(unit_type)

            audit_entry = AuditLog(
                id=uuid.uuid4(),
                tenant_admin_id=actor_admin_id,
                action=AuditAction.UPDATE,
                target_type=AuditTargetType.UNIT_TYPE,
                target_id=unit_type.id,
                audit_metadata={
                    "changed_fields": list(changed_fields.keys()),
                    "previous": previous_state,
                    "new": changed_fields,
                },
            )
            await self._audit_repo.log(audit_entry)

        return UnitTypeDTO.from_model(unit_type)
