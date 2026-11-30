import uuid
from uuid import UUID

from app.modules.identity.application.dtos import (
    CreateUnitTypeInput,
    UnitTypeDTO,
)
from app.modules.identity.application.errors import UnitTypeAlreadyExistsError
from app.modules.identity.application.validations.unit_type import (
    validate_create_unit_type_input,
)
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import AuditLog, UnitType
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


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
        # 1. Syntactic and format validation
        validated_input = validate_create_unit_type_input(input_data)

        # 2. Check for duplicate name in tenant schema
        existing = await self._unit_repo.get_unit_type_by_name(validated_input.name)
        if existing is not None:
            raise UnitTypeAlreadyExistsError(
                f"A unit type with name '{validated_input.name}' already exists"
            )

        # 3. Instantiate and persist UnitType
        unit_type = UnitType(
            id=uuid.uuid4(),
            name=validated_input.name,
            level=validated_input.level,
            capabilities=validated_input.capabilities,
        )
        created_unit_type = await self._unit_repo.create_unit_type(unit_type)

        # 4. Record AuditLog entry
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
