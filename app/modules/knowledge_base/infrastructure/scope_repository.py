from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_base.application.errors import ForbiddenError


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


async def assert_org_unit_in_scope(
    db: AsyncSession,
    role_name: str,
    user_org_unit_id: UUID | None,
    target_org_unit_id: UUID,
) -> set[UUID] | None:
    """Verify target_org_unit_id is within the user's accessible org-unit subtree."""
    allowed_ids = await get_accessible_org_unit_ids(db, role_name, user_org_unit_id)
    if allowed_ids is not None and target_org_unit_id not in allowed_ids:
        raise ForbiddenError("You do not have access to this organisation unit.")
    return allowed_ids
