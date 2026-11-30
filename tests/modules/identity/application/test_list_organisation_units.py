from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.application.dtos import (
    OrganisationUnitDetailDTO,
    UnitTypeSummaryDTO,
)
from app.modules.identity.application.list_organisation_units import (
    ListOrganisationUnits,
)
from app.modules.identity.domain.models import OrganisationUnit, UnitType
from app.modules.identity.domain.repository import OrganisationUnitRepository


@pytest.fixture
def mock_unit_repo() -> AsyncMock:
    return AsyncMock(spec=OrganisationUnitRepository)


@pytest.mark.asyncio
async def test_list_organisation_units_success(mock_unit_repo: AsyncMock) -> None:
    now = datetime.now(UTC)
    ut = UnitType(
        id=uuid4(),
        name="Headquarters",
        level=0,
        capabilities={},
        created_at=now,
    )
    ou = OrganisationUnit(
        id=uuid4(),
        unit_type_id=ut.id,
        parent_id=None,
        name="Headquarters",
        slug="headquarters",
        path="headquarters",
        created_at=now,
        updated_at=now,
    )
    ou.unit_type = ut

    ut2 = UnitType(
        id=uuid4(),
        name="Division",
        level=1,
        capabilities={},
        created_at=now,
    )
    ou2 = OrganisationUnit(
        id=uuid4(),
        unit_type_id=ut2.id,
        parent_id=ou.id,
        name="Retail Banking",
        slug="retail_banking",
        path="headquarters.retail_banking",
        created_at=now,
        updated_at=now,
    )
    ou2.unit_type = ut2

    mock_unit_repo.list_all.return_value = [ou, ou2]

    use_case = ListOrganisationUnits(mock_unit_repo)
    result = await use_case.execute()

    assert len(result) == 2
    assert isinstance(result[0], OrganisationUnitDetailDTO)
    assert result[0].id == ou.id
    assert result[0].name == "Headquarters"
    assert result[0].slug == "headquarters"
    assert result[0].path == "/headquarters"
    assert result[0].parent_id is None
    assert isinstance(result[0].unit_type, UnitTypeSummaryDTO)
    assert result[0].unit_type.id == ut.id
    assert result[0].unit_type.name == "Headquarters"
    assert result[0].unit_type.level == 0

    assert result[1].id == ou2.id
    assert result[1].name == "Retail Banking"
    assert result[1].slug == "retail-banking"
    assert result[1].path == "/headquarters/retail-banking"
    assert result[1].parent_id == ou.id
    assert result[1].unit_type.id == ut2.id
    assert result[1].unit_type.name == "Division"
    assert result[1].unit_type.level == 1

    mock_unit_repo.list_all.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_organisation_units_empty(mock_unit_repo: AsyncMock) -> None:
    mock_unit_repo.list_all.return_value = []

    use_case = ListOrganisationUnits(mock_unit_repo)
    result = await use_case.execute()

    assert result == []
    mock_unit_repo.list_all.assert_awaited_once()
