from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.modules.identity.domain.models import (
    AuditLog,
    OrganisationUnit,
    UnitType,
    User,
)
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    OrganisationUnitRepository,
)


class SqlAlchemyTenantOrganisationUnitRepository(OrganisationUnitRepository):
    """SQLAlchemy implementation of OrganisationUnitRepository in active tenant schema."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, unit_id: UUID) -> OrganisationUnit | None:
        result = await self._session.execute(
            select(OrganisationUnit).where(OrganisationUnit.id == unit_id)
        )
        return result.scalar_one_or_none()

    async def get_by_path(self, path: str) -> OrganisationUnit | None:
        result = await self._session.execute(
            select(OrganisationUnit).where(OrganisationUnit.path == path)
        )
        return result.scalar_one_or_none()

    async def get_unit_type_by_id(self, unit_type_id: UUID) -> UnitType | None:
        result = await self._session.execute(
            select(UnitType).where(UnitType.id == unit_type_id)
        )
        return result.scalar_one_or_none()

    async def get_unit_type_by_name(self, name: str) -> UnitType | None:
        result = await self._session.execute(
            select(UnitType).where(func.lower(UnitType.name) == name.strip().lower())
        )
        return result.scalar_one_or_none()

    async def list_unit_types(self) -> list[UnitType]:
        result = await self._session.execute(
            select(UnitType).order_by(UnitType.level.asc(), UnitType.name.asc())
        )
        return list(result.scalars().all())

    async def create_unit_type(self, unit_type: UnitType) -> UnitType:
        self._session.add(unit_type)
        await self._session.flush()
        return unit_type

    async def update_unit_type(self, unit_type: UnitType) -> UnitType:
        self._session.add(unit_type)
        await self._session.flush()
        return unit_type

    async def create(self, unit: OrganisationUnit) -> OrganisationUnit:
        self._session.add(unit)
        await self._session.flush()
        return unit

    async def list_all(self) -> list[OrganisationUnit]:
        result = await self._session.execute(
            select(OrganisationUnit)
            .options(joinedload(OrganisationUnit.unit_type))
            .order_by(OrganisationUnit.path.asc(), OrganisationUnit.name.asc())
        )
        return list(result.unique().scalars().all())

    async def has_children(self, unit_id: UUID) -> bool:
        result = await self._session.execute(
            select(func.count())
            .select_from(OrganisationUnit)
            .where(OrganisationUnit.parent_id == unit_id)
        )
        return (result.scalar() or 0) > 0

    async def has_users(self, unit_id: UUID) -> bool:
        result = await self._session.execute(
            select(func.count())
            .select_from(User)
            .where(User.organisation_unit_id == unit_id)
        )
        return (result.scalar() or 0) > 0

    async def count_units_with_unit_type(self, unit_type_id: UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(OrganisationUnit)
            .where(OrganisationUnit.unit_type_id == unit_type_id)
        )
        return result.scalar() or 0

    async def delete_unit(self, unit: OrganisationUnit) -> None:
        await self._session.delete(unit)
        await self._session.flush()

    async def delete_unit_type(self, unit_type: UnitType) -> None:
        await self._session.delete(unit_type)
        await self._session.flush()


class SqlAlchemyTenantAuditLogRepository(AuditLogRepository):
    """SQLAlchemy implementation of AuditLogRepository in active tenant schema."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def log(self, entry: AuditLog) -> AuditLog:
        self._session.add(entry)
        await self._session.flush()
        return entry
