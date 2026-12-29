from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.identity.domain.models import OrganisationUnit, UnitType


async def get_accessible_org_unit_ids(
    db: AsyncSession, role_name: str, user_org_unit_id: UUID | None
) -> set[UUID] | None:
    """Return None for admin (tenant-wide), set() if unassigned, or subtree IDs via CTE."""
    if role_name == "admin":
        return None
    if user_org_unit_id is None:
        return set()

    cte_sql = text(
        """
        WITH RECURSIVE org_tree AS (
            SELECT id
            FROM organisation_units
            WHERE id = :root_id
            UNION ALL
            SELECT ou.id
            FROM organisation_units ou
            INNER JOIN org_tree ot ON ou.parent_id = ot.id
        )
        SELECT id FROM org_tree
        """
    )
    result = await db.execute(cte_sql, {"root_id": user_org_unit_id})
    return {
        row[0] if isinstance(row[0], UUID) else UUID(str(row[0]))
        for row in result.all()
    }


async def check_unit_type_capability(
    db: AsyncSession, target_org_unit_id: UUID, required_capability: str
) -> bool:
    """Check whether the target organisation unit's unit_type has required_capability enabled."""
    stmt = (
        select(UnitType.capabilities)
        .join(OrganisationUnit, OrganisationUnit.unit_type_id == UnitType.id)
        .where(OrganisationUnit.id == target_org_unit_id)
    )
    capabilities = (await db.execute(stmt)).scalar_one_or_none()
    if not isinstance(capabilities, dict):
        return False
    return bool(capabilities.get(required_capability, False))


class SqlAlchemyOrgUnitScopeRepository:
    """SQLAlchemy adapter for OrgUnitScopePort."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_accessible_org_unit_ids(
        self, role_name: str, user_org_unit_id: UUID | None
    ) -> set[UUID] | None:
        return await get_accessible_org_unit_ids(
            self._session, role_name, user_org_unit_id
        )

    async def check_unit_type_capability(
        self, target_org_unit_id: UUID, required_capability: str
    ) -> bool:
        return await check_unit_type_capability(
            self._session, target_org_unit_id, required_capability
        )
