from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.application.dtos import UnitTypeDTO
from app.modules.identity.application.list_unit_types import ListUnitTypes
from app.modules.identity.domain.models import UnitType
from app.modules.identity.domain.repository import OrganisationUnitRepository


@pytest.fixture
def mock_unit_repo() -> AsyncMock:
    return AsyncMock(spec=OrganisationUnitRepository)


@pytest.mark.asyncio
async def test_list_unit_types_returns_dtos(mock_unit_repo: AsyncMock) -> None:
    now = datetime.now(UTC)
    ut1 = UnitType(
        id=uuid4(),
        name="Headquarters",
        level=0,
        capabilities={"can_have_departments": True},
        created_at=now,
    )
    ut2 = UnitType(
        id=uuid4(),
        name="Division",
        level=1,
        capabilities={"can_have_teams": True},
        created_at=now,
    )
    mock_unit_repo.list_unit_types.return_value = [ut1, ut2]

    use_case = ListUnitTypes(mock_unit_repo)
    result = await use_case.execute()

    assert len(result) == 2
    assert isinstance(result[0], UnitTypeDTO)
    assert result[0].id == ut1.id
    assert result[0].name == "Headquarters"
    assert result[0].level == 0
    assert result[0].capabilities == {"can_have_departments": True}

    assert result[1].id == ut2.id
    assert result[1].name == "Division"
    assert result[1].level == 1
    assert result[1].capabilities == {"can_have_teams": True}
    mock_unit_repo.list_unit_types.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_unit_types_empty(mock_unit_repo: AsyncMock) -> None:
    mock_unit_repo.list_unit_types.return_value = []

    use_case = ListUnitTypes(mock_unit_repo)
    result = await use_case.execute()

    assert result == []
    mock_unit_repo.list_unit_types.assert_awaited_once()
