from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.modules.identity.application.create_organisation_unit import (
    CreateOrganisationUnit,
)
from app.modules.identity.application.dtos import CreateOrganisationUnitInput
from app.modules.identity.application.errors import (
    InvalidHierarchyLevelError,
    OrganisationUnitAlreadyExistsError,
    ParentOrganisationUnitNotFoundError,
    UnitTypeNotFoundError,
)
from app.modules.identity.domain.enums import AuditAction, AuditTargetType
from app.modules.identity.domain.models import (
    AuditLog,
    OrganisationUnit,
    UnitType,
)
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


class InMemoryOrganisationUnitRepository(OrganisationUnitRepository):
    def __init__(self) -> None:
        self.units: dict[UUID, OrganisationUnit] = {}
        self.unit_types: dict[UUID, UnitType] = {}

    async def get_by_id(self, unit_id: UUID) -> OrganisationUnit | None:
        return self.units.get(unit_id)

    async def get_by_path(self, path: str) -> OrganisationUnit | None:
        for u in self.units.values():
            if str(u.path) == path:
                return u
        return None

    async def get_unit_type_by_id(self, unit_type_id: UUID) -> UnitType | None:
        return self.unit_types.get(unit_type_id)

    async def create(self, unit: OrganisationUnit) -> OrganisationUnit:
        self.units[unit.id] = unit
        return unit


class InMemoryAuditLogRepository(AuditLogRepository):
    def __init__(self) -> None:
        self.logs: list[AuditLog] = []

    async def log(self, entry: AuditLog) -> AuditLog:
        self.logs.append(entry)
        return entry


@pytest.fixture
def unit_repo() -> InMemoryOrganisationUnitRepository:
    repo = InMemoryOrganisationUnitRepository()
    # Seed default unit types
    hq_type = UnitType(
        id=uuid4(),
        name="Headquarters",
        level=0,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    division_type = UnitType(
        id=uuid4(),
        name="Division",
        level=1,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    dept_type = UnitType(
        id=uuid4(),
        name="Department",
        level=2,
        capabilities={},
        created_at=datetime.now(UTC),
    )
    repo.unit_types[hq_type.id] = hq_type
    repo.unit_types[division_type.id] = division_type
    repo.unit_types[dept_type.id] = dept_type

    # Seed root HQ organisation unit
    hq_unit = OrganisationUnit(
        id=uuid4(),
        unit_type_id=hq_type.id,
        parent_id=None,
        name="Headquarters",
        slug="hq",
        path="hq",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    repo.units[hq_unit.id] = hq_unit
    return repo


@pytest.fixture
def audit_repo() -> InMemoryAuditLogRepository:
    return InMemoryAuditLogRepository()


@pytest.mark.asyncio
async def test_create_child_organisation_unit_success(
    unit_repo: InMemoryOrganisationUnitRepository,
    audit_repo: InMemoryAuditLogRepository,
) -> None:
    use_case = CreateOrganisationUnit(unit_repo, audit_repo)
    actor_admin_id = uuid4()

    # Find HQ root unit and Division unit type
    hq_unit = next(u for u in unit_repo.units.values() if u.slug == "hq")
    division_type = next(
        ut for ut in unit_repo.unit_types.values() if ut.name == "Division"
    )

    inp = CreateOrganisationUnitInput(
        name="Retail Banking",
        unit_type_id=division_type.id,
        parent_id=hq_unit.id,
    )

    result = await use_case.execute(inp, actor_admin_id=actor_admin_id)

    assert result.name == "Retail Banking"
    assert result.slug == "retail-banking"
    assert result.path == "/hq/retail-banking"
    assert result.parent_id == hq_unit.id
    assert result.unit_type.id == division_type.id

    # Verify organisation unit was persisted
    saved_unit = await unit_repo.get_by_id(result.id)
    assert saved_unit is not None
    assert saved_unit.name == "Retail Banking"

    # Verify audit log was recorded
    assert len(audit_repo.logs) == 1
    audit = audit_repo.logs[0]
    assert audit.tenant_admin_id == actor_admin_id
    assert audit.action == AuditAction.CREATE
    assert audit.target_type == AuditTargetType.ORGANISATION_UNIT
    assert audit.target_id == result.id
    assert audit.audit_metadata["slug"] == "retail_banking"
    assert audit.audit_metadata["unit_type_name"] == "Division"


@pytest.mark.asyncio
async def test_create_unit_fails_when_unit_type_missing(
    unit_repo: InMemoryOrganisationUnitRepository,
    audit_repo: InMemoryAuditLogRepository,
) -> None:
    use_case = CreateOrganisationUnit(unit_repo, audit_repo)
    non_existent_type_id = uuid4()

    inp = CreateOrganisationUnitInput(
        name="Security",
        unit_type_id=non_existent_type_id,
    )

    with pytest.raises(UnitTypeNotFoundError, match="does not exist"):
        await use_case.execute(inp, actor_admin_id=uuid4())

    assert len(audit_repo.logs) == 0


@pytest.mark.asyncio
async def test_create_unit_fails_when_parent_missing(
    unit_repo: InMemoryOrganisationUnitRepository,
    audit_repo: InMemoryAuditLogRepository,
) -> None:
    use_case = CreateOrganisationUnit(unit_repo, audit_repo)
    division_type = next(
        ut for ut in unit_repo.unit_types.values() if ut.name == "Division"
    )
    non_existent_parent_id = uuid4()

    inp = CreateOrganisationUnitInput(
        name="Retail Banking",
        unit_type_id=division_type.id,
        parent_id=non_existent_parent_id,
    )

    with pytest.raises(ParentOrganisationUnitNotFoundError, match="does not exist"):
        await use_case.execute(inp, actor_admin_id=uuid4())

    assert len(audit_repo.logs) == 0


@pytest.mark.asyncio
async def test_create_unit_fails_on_invalid_hierarchy_level(
    unit_repo: InMemoryOrganisationUnitRepository,
    audit_repo: InMemoryAuditLogRepository,
) -> None:
    use_case = CreateOrganisationUnit(unit_repo, audit_repo)
    hq_unit = next(u for u in unit_repo.units.values() if u.slug == "hq")
    hq_type = next(
        ut for ut in unit_repo.unit_types.values() if ut.name == "Headquarters"
    )

    # Trying to create another Headquarters (level 0) under Headquarters (level 0)
    inp = CreateOrganisationUnitInput(
        name="Secondary HQ",
        unit_type_id=hq_type.id,
        parent_id=hq_unit.id,
    )

    with pytest.raises(InvalidHierarchyLevelError, match="must be subordinate"):
        await use_case.execute(inp, actor_admin_id=uuid4())


@pytest.mark.asyncio
async def test_create_unit_fails_on_duplicate_path(
    unit_repo: InMemoryOrganisationUnitRepository,
    audit_repo: InMemoryAuditLogRepository,
) -> None:
    use_case = CreateOrganisationUnit(unit_repo, audit_repo)
    hq_unit = next(u for u in unit_repo.units.values() if u.slug == "hq")
    division_type = next(
        ut for ut in unit_repo.unit_types.values() if ut.name == "Division"
    )

    inp = CreateOrganisationUnitInput(
        name="Digital",
        slug="digital",
        unit_type_id=division_type.id,
        parent_id=hq_unit.id,
    )

    await use_case.execute(inp, actor_admin_id=uuid4())

    # Try creating again with the exact same path
    with pytest.raises(OrganisationUnitAlreadyExistsError, match="already exists"):
        await use_case.execute(inp, actor_admin_id=uuid4())
