from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.application.delete_organisation_unit import (
    DeleteOrganisationUnit,
)
from app.modules.identity.application.dtos import DeleteOrganisationUnitResult
from app.modules.identity.application.errors import (
    OrganisationUnitHasChildrenError,
    OrganisationUnitHasUsersError,
    OrganisationUnitNotFoundError,
    UnitTypeInUseError,
)
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import AuditLog, OrganisationUnit, UnitType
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
async def test_delete_org_unit_success(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_id = uuid4()
    unit_type_id = uuid4()

    unit_type = UnitType(
        id=unit_type_id,
        name="Branch",
        level=2,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    unit = OrganisationUnit(
        id=unit_id,
        name="Bole Branch",
        slug="bole_branch",
        path="hq.bole_branch",
        unit_type_id=unit_type_id,
        parent_id=uuid4(),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    mock_unit_repo.get_by_id.return_value = unit
    mock_unit_repo.has_children.return_value = False
    mock_unit_repo.has_users.return_value = False
    mock_unit_repo.get_unit_type_by_id.return_value = unit_type
    mock_unit_repo.count_units_with_unit_type.return_value = 1
    mock_audit_repo.log.side_effect = lambda log: log

    use_case = DeleteOrganisationUnit(mock_unit_repo, mock_audit_repo)
    result = await use_case.execute(unit_id, actor_admin_id=admin_id)

    assert isinstance(result, DeleteOrganisationUnitResult)
    assert result.id == unit_id
    assert result.name == "Bole Branch"
    assert result.deleted_unit_type_id == unit_type_id
    assert "successfully deleted" in result.message

    mock_unit_repo.delete_unit.assert_awaited_once_with(unit)
    mock_unit_repo.delete_unit_type.assert_awaited_once_with(unit_type)

    assert mock_audit_repo.log.await_count == 2
    audit_calls = [call[0][0] for call in mock_audit_repo.log.await_args_list]
    ou_audit = audit_calls[0]
    ut_audit = audit_calls[1]

    assert isinstance(ou_audit, AuditLog)
    assert ou_audit.action == AuditAction.DELETE
    assert ou_audit.target_type == AuditTargetType.ORGANISATION_UNIT
    assert ou_audit.target_id == unit_id

    assert isinstance(ut_audit, AuditLog)
    assert ut_audit.action == AuditAction.DELETE
    assert ut_audit.target_type == AuditTargetType.UNIT_TYPE
    assert ut_audit.target_id == unit_type_id


@pytest.mark.asyncio
async def test_delete_org_unit_not_found(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_id = uuid4()
    mock_unit_repo.get_by_id.return_value = None

    use_case = DeleteOrganisationUnit(mock_unit_repo, mock_audit_repo)
    with pytest.raises(OrganisationUnitNotFoundError, match="was not found"):
        await use_case.execute(unit_id, actor_admin_id=admin_id)

    mock_unit_repo.delete_unit.assert_not_awaited()
    mock_unit_repo.delete_unit_type.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_org_unit_has_children_conflict(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_id = uuid4()
    unit = OrganisationUnit(
        id=unit_id,
        name="Headquarters",
        slug="hq",
        path="hq",
        unit_type_id=uuid4(),
        parent_id=None,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    mock_unit_repo.get_by_id.return_value = unit
    mock_unit_repo.has_children.return_value = True

    use_case = DeleteOrganisationUnit(mock_unit_repo, mock_audit_repo)
    with pytest.raises(
        OrganisationUnitHasChildrenError, match="subordinate child units"
    ):
        await use_case.execute(unit_id, actor_admin_id=admin_id)

    mock_unit_repo.delete_unit.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_org_unit_has_users_conflict(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_id = uuid4()
    unit = OrganisationUnit(
        id=unit_id,
        name="Branch",
        slug="branch",
        path="hq.branch",
        unit_type_id=uuid4(),
        parent_id=uuid4(),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    mock_unit_repo.get_by_id.return_value = unit
    mock_unit_repo.has_children.return_value = False
    mock_unit_repo.has_users.return_value = True

    use_case = DeleteOrganisationUnit(mock_unit_repo, mock_audit_repo)
    with pytest.raises(
        OrganisationUnitHasUsersError, match="users are currently assigned"
    ):
        await use_case.execute(unit_id, actor_admin_id=admin_id)

    mock_unit_repo.delete_unit.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_org_unit_unit_type_in_use_conflict(
    mock_unit_repo: AsyncMock,
    mock_audit_repo: AsyncMock,
) -> None:
    admin_id = uuid4()
    unit_id = uuid4()
    unit_type_id = uuid4()

    unit_type = UnitType(
        id=unit_type_id,
        name="Branch",
        level=2,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    unit = OrganisationUnit(
        id=unit_id,
        name="Bole Branch",
        slug="bole_branch",
        path="hq.bole_branch",
        unit_type_id=unit_type_id,
        parent_id=uuid4(),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    mock_unit_repo.get_by_id.return_value = unit
    mock_unit_repo.has_children.return_value = False
    mock_unit_repo.has_users.return_value = False
    mock_unit_repo.get_unit_type_by_id.return_value = unit_type
    mock_unit_repo.count_units_with_unit_type.return_value = (
        2  # another unit uses this type
    )

    use_case = DeleteOrganisationUnit(mock_unit_repo, mock_audit_repo)
    with pytest.raises(UnitTypeInUseError, match="in use by 1 other organisation unit"):
        await use_case.execute(unit_id, actor_admin_id=admin_id)

    mock_unit_repo.delete_unit.assert_not_awaited()
    mock_unit_repo.delete_unit_type.assert_not_awaited()
