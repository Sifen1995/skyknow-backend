from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.application.create_unit_type import CreateUnitType
from app.modules.identity.application.dtos import CreateUnitTypeInput, UnitTypeDTO
from app.modules.identity.application.errors import UnitTypeAlreadyExistsError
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
async def test_create_unit_type_success(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    mock_unit_repo.get_unit_type_by_name.return_value = None

    async def fake_create(ut: UnitType) -> UnitType:
        ut.created_at = datetime.now(UTC)
        return ut

    mock_unit_repo.create_unit_type.side_effect = fake_create
    mock_audit_repo.log.side_effect = lambda log: log

    use_case = CreateUnitType(mock_unit_repo, mock_audit_repo)
    input_data = CreateUnitTypeInput(
        name="Division",
        level=1,
        capabilities={"can_have_branches": True},
    )

    result = await use_case.execute(input_data, actor_admin_id=admin_id)

    assert isinstance(result, UnitTypeDTO)
    assert result.name == "Division"
    assert result.level == 1
    assert result.capabilities == {"can_have_branches": True}

    mock_unit_repo.get_unit_type_by_name.assert_awaited_once_with("Division")
    mock_unit_repo.create_unit_type.assert_awaited_once()

    # Check audit log was recorded
    mock_audit_repo.log.assert_awaited_once()
    audit_call = mock_audit_repo.log.await_args[0][0]
    assert isinstance(audit_call, AuditLog)
    assert audit_call.tenant_admin_id == admin_id
    assert audit_call.action == AuditAction.CREATE
    assert audit_call.target_type == AuditTargetType.UNIT_TYPE
    assert audit_call.audit_metadata["name"] == "Division"
    assert audit_call.audit_metadata["level"] == 1


@pytest.mark.asyncio
async def test_create_unit_type_duplicate_name_conflict(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    existing_ut = UnitType(
        id=uuid4(),
        name="Division",
        level=1,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    mock_unit_repo.get_unit_type_by_name.return_value = existing_ut

    use_case = CreateUnitType(mock_unit_repo, mock_audit_repo)
    input_data = CreateUnitTypeInput(name="Division", level=1)

    with pytest.raises(UnitTypeAlreadyExistsError, match="already exists"):
        await use_case.execute(input_data, actor_admin_id=admin_id)

    mock_unit_repo.create_unit_type.assert_not_awaited()
    mock_audit_repo.log.assert_not_awaited()
