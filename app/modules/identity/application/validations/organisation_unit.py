import re
from uuid import UUID

from app.modules.identity.application.dtos import CreateOrganisationUnitInput
from app.modules.identity.application.errors import (
    InvalidOrganisationUnitDataError,
)

SLUG_PATTERN = re.compile(r"^[a-z0-9_-]+$")


def slugify_name(name: str) -> str:
    """Generate a valid slug string from an organisation unit name (e.g. 'Bole Branch' -> 'bole-branch')."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", name.strip().lower()).strip("-")
    return cleaned


def validate_create_organisation_unit_input(
    input_data: CreateOrganisationUnitInput,
) -> CreateOrganisationUnitInput:
    """Validate organisation unit input fields before use case execution."""
    raw_name = input_data.name.strip() if input_data.name else ""
    if not raw_name:
        raise InvalidOrganisationUnitDataError("Organisation unit name cannot be empty")
    if len(raw_name) > 150:
        raise InvalidOrganisationUnitDataError(
            "Organisation unit name cannot exceed 150 characters"
        )

    # Validate or generate slug
    if input_data.slug and input_data.slug.strip():
        slug = input_data.slug.strip().lower()
    else:
        slug = slugify_name(raw_name)

    if not slug:
        raise InvalidOrganisationUnitDataError("Organisation unit slug cannot be empty")

    if len(slug) > 64:
        raise InvalidOrganisationUnitDataError(
            "Organisation unit slug cannot exceed 64 characters"
        )

    if not SLUG_PATTERN.match(slug):
        raise InvalidOrganisationUnitDataError(
            f"Invalid slug '{slug}': must only contain lowercase letters, numbers, hyphens, and underscores"
        )

    # Validate UUID types
    if not isinstance(input_data.unit_type_id, UUID):
        raise InvalidOrganisationUnitDataError("Invalid unit_type_id format")

    if input_data.parent_id is not None and not isinstance(input_data.parent_id, UUID):
        raise InvalidOrganisationUnitDataError("Invalid parent_id format")

    return CreateOrganisationUnitInput(
        name=raw_name,
        unit_type_id=input_data.unit_type_id,
        parent_id=input_data.parent_id,
        slug=slug,
    )
