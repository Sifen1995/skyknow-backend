from typing import Any

from app.modules.identity.application.dtos import (
    CreateUnitTypeInput,
    UpdateUnitTypeInput,
)
from app.modules.identity.application.errors import InvalidUnitTypeDataError

MAX_NAME_LENGTH = 100
MAX_SMALLINT = 32767


def validate_create_unit_type_input(
    input_data: CreateUnitTypeInput,
) -> CreateUnitTypeInput:
    """Validate unit type fields before creation."""
    raw_name = input_data.name.strip() if input_data.name else ""
    if not raw_name:
        raise InvalidUnitTypeDataError("Unit type name cannot be empty")

    if len(raw_name) > MAX_NAME_LENGTH:
        raise InvalidUnitTypeDataError(
            f"Unit type name cannot exceed {MAX_NAME_LENGTH} characters"
        )

    if not isinstance(input_data.level, int) or isinstance(input_data.level, bool):
        raise InvalidUnitTypeDataError("Hierarchy level must be an integer")

    if input_data.level < 0:
        raise InvalidUnitTypeDataError("Hierarchy level cannot be negative")

    if input_data.level > MAX_SMALLINT:
        raise InvalidUnitTypeDataError(f"Hierarchy level cannot exceed {MAX_SMALLINT}")

    capabilities: dict[str, Any] = (
        dict(input_data.capabilities)
        if isinstance(input_data.capabilities, dict)
        else {}
    )

    return CreateUnitTypeInput(
        name=raw_name,
        level=input_data.level,
        capabilities=capabilities,
    )


def validate_update_unit_type_input(
    input_data: UpdateUnitTypeInput,
) -> UpdateUnitTypeInput:
    """Validate unit type fields before partial update."""
    validated_name: str | None = None
    if input_data.name is not None:
        raw_name = input_data.name.strip()
        if not raw_name:
            raise InvalidUnitTypeDataError("Unit type name cannot be empty")
        if len(raw_name) > MAX_NAME_LENGTH:
            raise InvalidUnitTypeDataError(
                f"Unit type name cannot exceed {MAX_NAME_LENGTH} characters"
            )
        validated_name = raw_name

    validated_level: int | None = None
    if input_data.level is not None:
        if not isinstance(input_data.level, int) or isinstance(input_data.level, bool):
            raise InvalidUnitTypeDataError("Hierarchy level must be an integer")
        if input_data.level < 0:
            raise InvalidUnitTypeDataError("Hierarchy level cannot be negative")
        if input_data.level > MAX_SMALLINT:
            raise InvalidUnitTypeDataError(
                f"Hierarchy level cannot exceed {MAX_SMALLINT}"
            )
        validated_level = input_data.level

    validated_capabilities: dict[str, Any] | None = None
    if input_data.capabilities is not None:
        if not isinstance(input_data.capabilities, dict):
            raise InvalidUnitTypeDataError("Capabilities must be a dictionary")
        validated_capabilities = dict(input_data.capabilities)

    return UpdateUnitTypeInput(
        name=validated_name,
        level=validated_level,
        capabilities=validated_capabilities,
    )


__all__ = [
    "MAX_NAME_LENGTH",
    "MAX_SMALLINT",
    "validate_create_unit_type_input",
    "validate_update_unit_type_input",
]
