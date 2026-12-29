import pytest

from app.modules.identity.application.dtos import (
    CreateUnitTypeInput,
    UpdateUnitTypeInput,
)
from app.modules.identity.application.errors import InvalidUnitTypeDataError
from app.modules.identity.application.validations.unit_type import (
    validate_create_unit_type_input,
    validate_update_unit_type_input,
)


def test_validate_unit_type_valid() -> None:
    input_data = CreateUnitTypeInput(
        name="  Division  ",
        level=1,
        capabilities={"can_have_branches": True},
    )
    result = validate_create_unit_type_input(input_data)
    assert result.name == "Division"
    assert result.level == 1
    assert result.capabilities == {"can_have_branches": True}


def test_validate_unit_type_empty_name() -> None:
    input_data = CreateUnitTypeInput(name="   ", level=1)
    with pytest.raises(InvalidUnitTypeDataError, match="name cannot be empty"):
        validate_create_unit_type_input(input_data)


def test_validate_unit_type_name_too_long() -> None:
    input_data = CreateUnitTypeInput(name="A" * 101, level=1)
    with pytest.raises(InvalidUnitTypeDataError, match="cannot exceed 100 characters"):
        validate_create_unit_type_input(input_data)


def test_validate_unit_type_negative_level() -> None:
    input_data = CreateUnitTypeInput(name="Branch", level=-1)
    with pytest.raises(InvalidUnitTypeDataError, match="cannot be negative"):
        validate_create_unit_type_input(input_data)


def test_validate_unit_type_level_exceeds_max() -> None:
    input_data = CreateUnitTypeInput(name="Branch", level=32768)
    with pytest.raises(InvalidUnitTypeDataError, match="cannot exceed 32767"):
        validate_create_unit_type_input(input_data)


def test_validate_unit_type_non_int_level() -> None:
    # Bypassing pydantic coercion to test domain validation
    input_data = CreateUnitTypeInput.model_construct(name="Branch", level=True)
    with pytest.raises(InvalidUnitTypeDataError, match="must be an integer"):
        validate_create_unit_type_input(input_data)

    input_data2 = CreateUnitTypeInput.model_construct(name="Branch", level="not_an_int")  # type: ignore[arg-type]
    with pytest.raises(InvalidUnitTypeDataError, match="must be an integer"):
        validate_create_unit_type_input(input_data2)


def test_validate_update_unit_type_all_none() -> None:
    input_data = UpdateUnitTypeInput()
    result = validate_update_unit_type_input(input_data)
    assert result.name is None
    assert result.level is None
    assert result.capabilities is None


def test_validate_update_unit_type_partial_fields() -> None:
    input_data = UpdateUnitTypeInput(name="  New Name  ")
    result = validate_update_unit_type_input(input_data)
    assert result.name == "New Name"
    assert result.level is None
    assert result.capabilities is None


def test_validate_update_unit_type_invalid_name() -> None:
    input_data = UpdateUnitTypeInput(name="   ")
    with pytest.raises(InvalidUnitTypeDataError, match="name cannot be empty"):
        validate_update_unit_type_input(input_data)

    input_data_too_long = UpdateUnitTypeInput(name="A" * 101)
    with pytest.raises(InvalidUnitTypeDataError, match="cannot exceed 100 characters"):
        validate_update_unit_type_input(input_data_too_long)


def test_validate_update_unit_type_invalid_level() -> None:
    input_data_negative = UpdateUnitTypeInput(level=-1)
    with pytest.raises(InvalidUnitTypeDataError, match="cannot be negative"):
        validate_update_unit_type_input(input_data_negative)

    input_data_too_high = UpdateUnitTypeInput(level=40000)
    with pytest.raises(InvalidUnitTypeDataError, match="cannot exceed 32767"):
        validate_update_unit_type_input(input_data_too_high)

    input_data_bool = UpdateUnitTypeInput.model_construct(level=True)
    with pytest.raises(InvalidUnitTypeDataError, match="must be an integer"):
        validate_update_unit_type_input(input_data_bool)


def test_validate_update_unit_type_invalid_capabilities() -> None:
    input_data = UpdateUnitTypeInput.model_construct(capabilities="invalid")  # type: ignore[arg-type]
    with pytest.raises(InvalidUnitTypeDataError, match="must be a dictionary"):
        validate_update_unit_type_input(input_data)
