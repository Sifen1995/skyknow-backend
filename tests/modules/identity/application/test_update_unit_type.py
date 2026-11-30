from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.application.dtos import UnitTypeDTO, UpdateUnitTypeInput
from app.modules.identity.application.errors import (
    UnitTypeAlreadyExistsError,
    UnitTypeNotFoundError,
)
from app.modules.identity.application.update_unit_type import UpdateUnitType
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import AuditLog, UnitType
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


@pytest.fixture
def mock_unit_repo() -> AsyncMock:
    return AsyncMock(spec=OrganisationUnitRepository)


@pytest.fixture
def mock_audit_repo() -> AsyncMock:
    return AsyncMock(spec=AuditLogRepository)


@pytest.mark.asyncio
async def test_update_unit_type_partial_name_success(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_type_id = uuid4()
    existing_ut = UnitType(
        id=unit_type_id,
        name="Branch",
        level=2,
        capabilities={"can_have_teams": True},
        created_at=datetime.now(UTC),
    )
    mock_unit_repo.get_unit_type_by_id.return_value = existing_ut
    mock_unit_repo.get_unit_type_by_name.return_value = None
    mock_unit_repo.update_unit_type.side_effect = lambda ut: ut
    mock_audit_repo.log.side_effect = lambda log: log

    use_case = UpdateUnitType(mock_unit_repo, mock_audit_repo)
    input_data = UpdateUnitTypeInput(name="Regional Branch")

    result = await use_case.execute(unit_type_id, input_data, actor_admin_id=admin_id)

    assert isinstance(result, UnitTypeDTO)
    assert result.id == unit_type_id
    assert result.name == "Regional Branch"
    # Unchanged fields
    assert result.level == 2
    assert result.capabilities == {"can_have_teams": True}

    mock_unit_repo.update_unit_type.assert_awaited_once_with(existing_ut)
    mock_audit_repo.log.assert_awaited_once()
    audit_call = mock_audit_repo.log.await_args[0][0]
    assert isinstance(audit_call, AuditLog)
    assert audit_call.action == AuditAction.UPDATE
    assert audit_call.target_type == AuditTargetType.UNIT_TYPE
    assert audit_call.target_id == unit_type_id
    assert audit_call.audit_metadata["changed_fields"] == ["name"]
    assert audit_call.audit_metadata["previous"]["name"] == "Branch"
    assert audit_call.audit_metadata["new"]["name"] == "Regional Branch"


@pytest.mark.asyncio
async def test_update_unit_type_partial_level_and_capabilities(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_type_id = uuid4()
    existing_ut = UnitType(
        id=unit_type_id,
        name="Department",
        level=3,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    mock_unit_repo.get_unit_type_by_id.return_value = existing_ut
    mock_unit_repo.update_unit_type.side_effect = lambda ut: ut

    use_case = UpdateUnitType(mock_unit_repo, mock_audit_repo)
    input_data = UpdateUnitTypeInput(
        level=4,
        capabilities={"can_have_subteams": True},
    )

    result = await use_case.execute(unit_type_id, input_data, actor_admin_id=admin_id)

    assert result.name == "Department"  # Unchanged
    assert result.level == 4  # Changed
    assert result.capabilities == {"can_have_subteams": True}  # Changed

    mock_unit_repo.get_unit_type_by_name.assert_not_awaited()
    mock_unit_repo.update_unit_type.assert_awaited_once()
    mock_audit_repo.log.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_unit_type_no_fields_changed(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_type_id = uuid4()
    existing_ut = UnitType(
        id=unit_type_id,
        name="Division",
        level=1,
        capabilities={"can_have_branches": True},
        created_at=datetime.now(UTC),
    )
    mock_unit_repo.get_unit_type_by_id.return_value = existing_ut

    use_case = UpdateUnitType(mock_unit_repo, mock_audit_repo)
    # Passed values identical to existing values
    input_data = UpdateUnitTypeInput(
        name="Division",
        level=1,
        capabilities={"can_have_branches": True},
    )

    result = await use_case.execute(unit_type_id, input_data, actor_admin_id=admin_id)

    assert result.name == "Division"
    mock_unit_repo.update_unit_type.assert_not_awaited()
    mock_audit_repo.log.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_unit_type_not_found(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_type_id = uuid4()
    mock_unit_repo.get_unit_type_by_id.return_value = None

    use_case = UpdateUnitType(mock_unit_repo, mock_audit_repo)
    input_data = UpdateUnitTypeInput(name="Nonexistent")

    with pytest.raises(UnitTypeNotFoundError, match="does not exist"):
        await use_case.execute(unit_type_id, input_data, actor_admin_id=admin_id)


@pytest.mark.asyncio
async def test_update_unit_type_duplicate_name_conflict(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_type_id = uuid4()
    other_unit_type_id = uuid4()

    existing_ut = UnitType(
        id=unit_type_id,
        name="Branch",
        level=2,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    conflict_ut = UnitType(
        id=other_unit_type_id,
        name="Division",
        level=1,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    mock_unit_repo.get_unit_type_by_id.return_value = existing_ut
    mock_unit_repo.get_unit_type_by_name.return_value = conflict_ut

    use_case = UpdateUnitType(mock_unit_repo, mock_audit_repo)
    input_data = UpdateUnitTypeInput(name="Division")

    with pytest.raises(UnitTypeAlreadyExistsError, match="already exists"):
        await use_case.execute(unit_type_id, input_data, actor_admin_id=admin_id)

    mock_unit_repo.update_unit_type.assert_not_awaited()
    mock_audit_repo.log.assert_not_awaited()
