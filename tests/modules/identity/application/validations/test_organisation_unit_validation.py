from uuid import uuid4

import pytest

from app.modules.identity.application.dtos import CreateOrganisationUnitInput
from app.modules.identity.application.errors import (
    InvalidOrganisationUnitDataError,
)
from app.modules.identity.application.validations.organisation_unit import (
    slugify_name,
    validate_create_organisation_unit_input,
)


def test_slugify_name() -> None:
    assert slugify_name("Engineering & Technology") == "engineering-technology"
    assert slugify_name("HQ - Finance") == "hq-finance"
    assert slugify_name("Customer Support 24/7") == "customer-support-24-7"
    assert slugify_name("Bole Branch") == "bole-branch"


def test_validate_valid_input_auto_slug() -> None:
    unit_type_id = uuid4()
    parent_id = uuid4()
    inp = CreateOrganisationUnitInput(
        name="Digital Banking",
        unit_type_id=unit_type_id,
        parent_id=parent_id,
    )
    validated = validate_create_organisation_unit_input(inp)
    assert validated.name == "Digital Banking"
    assert validated.slug == "digital-banking"
    assert validated.unit_type_id == unit_type_id
    assert validated.parent_id == parent_id


def test_validate_custom_valid_slug() -> None:
    unit_type_id = uuid4()
    inp = CreateOrganisationUnitInput(
        name="Digital Banking Division",
        unit_type_id=unit_type_id,
        slug="digital-bank",
    )
    validated = validate_create_organisation_unit_input(inp)
    assert validated.slug == "digital-bank"


def test_validate_empty_name_raises_error() -> None:
    with pytest.raises(InvalidOrganisationUnitDataError, match="name cannot be empty"):
        validate_create_organisation_unit_input(
            CreateOrganisationUnitInput(
                name="   ",
                unit_type_id=uuid4(),
            )
        )


def test_validate_name_too_long_raises_error() -> None:
    long_name = "A" * 151
    with pytest.raises(InvalidOrganisationUnitDataError, match="cannot exceed 150"):
        validate_create_organisation_unit_input(
            CreateOrganisationUnitInput(
                name=long_name,
                unit_type_id=uuid4(),
            )
        )


def test_validate_invalid_slug_chars_raises_error() -> None:
    with pytest.raises(InvalidOrganisationUnitDataError, match="Invalid slug"):
        validate_create_organisation_unit_input(
            CreateOrganisationUnitInput(
                name="Legal",
                unit_type_id=uuid4(),
                slug="legal-department!",
            )
        )


def test_validate_slug_too_long_raises_error() -> None:
    long_slug = "a" * 65
    with pytest.raises(InvalidOrganisationUnitDataError, match="cannot exceed 64"):
        validate_create_organisation_unit_input(
            CreateOrganisationUnitInput(
                name="Legal",
                unit_type_id=uuid4(),
                slug=long_slug,
            )
        )
