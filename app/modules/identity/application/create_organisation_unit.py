import uuid
from uuid import UUID

from app.modules.identity.application.dtos import (
    CreateOrganisationUnitInput,
    OrganisationUnitDTO,
)
from app.modules.identity.application.errors import (
    InvalidHierarchyLevelError,
    OrganisationUnitAlreadyExistsError,
    ParentOrganisationUnitNotFoundError,
    UnitTypeNotFoundError,
)
from app.modules.identity.application.validations.organisation_unit import (
    validate_create_organisation_unit_input,
)
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import AuditLog, OrganisationUnit
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


class CreateOrganisationUnit:
    """Use case to create an organisation unit and record an audit log."""

    def __init__(
        self,
        unit_repository: OrganisationUnitRepository,
        audit_repository: AuditLogRepository,
    ) -> None:
        self._unit_repo = unit_repository
        self._audit_repo = audit_repository

    async def execute(
        self,
        input_data: CreateOrganisationUnitInput,
        *,
        actor_admin_id: UUID,
    ) -> OrganisationUnitDTO:
        # 1. Syntactic and format validation
        validated_input = validate_create_organisation_unit_input(input_data)
        api_slug = validated_input.slug or ""
        db_slug = api_slug.replace("-", "_")

        # 2. Verify target unit type exists
        unit_type = await self._unit_repo.get_unit_type_by_id(
            validated_input.unit_type_id
        )
        if unit_type is None:
            raise UnitTypeNotFoundError(
                f"Unit type with id '{validated_input.unit_type_id}' does not exist"
            )

        # 3. Handle hierarchy & parent validation
        parent: OrganisationUnit | None = None
        if validated_input.parent_id is not None:
            parent = await self._unit_repo.get_by_id(validated_input.parent_id)
            if parent is None:
                raise ParentOrganisationUnitNotFoundError(
                    f"Parent organisation unit with id '{validated_input.parent_id}' does not exist"
                )

            # Retrieve parent unit type to enforce hierarchical level constraints
            parent_unit_type = await self._unit_repo.get_unit_type_by_id(
                parent.unit_type_id
            )
            if (
                parent_unit_type is not None
                and unit_type.level <= parent_unit_type.level
            ):
                raise InvalidHierarchyLevelError(
                    f"Unit type '{unit_type.name}' (level {unit_type.level}) must be subordinate "
                    f"to parent '{parent.name}' unit type '{parent_unit_type.name}' (level {parent_unit_type.level})"
                )

            db_path = f"{parent.path}.{db_slug}"
        else:
            db_path = db_slug

        # 4. Check for duplicate path conflict
        existing_unit = await self._unit_repo.get_by_path(db_path)
        if existing_unit is not None:
            raise OrganisationUnitAlreadyExistsError(
                f"An organisation unit with path '{db_path}' already exists"
            )

        # 5. Instantiate and persist OrganisationUnit
        new_unit = OrganisationUnit(
            id=uuid.uuid4(),
            unit_type_id=unit_type.id,
            parent_id=validated_input.parent_id,
            name=validated_input.name,
            slug=db_slug,
            path=db_path,
        )
        created_unit = await self._unit_repo.create(new_unit)
        created_unit.unit_type = unit_type

        # 6. Record AuditLog entry
        audit_entry = AuditLog(
            id=uuid.uuid4(),
            tenant_admin_id=actor_admin_id,
            action=AuditAction.CREATE,
            target_type=AuditTargetType.ORGANISATION_UNIT,
            target_id=created_unit.id,
            audit_metadata={
                "name": created_unit.name,
                "slug": created_unit.slug,
                "path": str(created_unit.path),
                "unit_type_id": str(unit_type.id),
                "unit_type_name": unit_type.name,
                "unit_type_level": unit_type.level,
                "parent_id": (
                    str(validated_input.parent_id)
                    if validated_input.parent_id
                    else None
                ),
            },
        )
        await self._audit_repo.log(audit_entry)

        return OrganisationUnitDTO.from_model(created_unit)
