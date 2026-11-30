from app.modules.identity.application.dtos import UnitTypeDTO
from app.modules.identity.domain.repository import OrganisationUnitRepository


class ListUnitTypes:
    """Use case to retrieve all organizational unit types."""

    def __init__(self, unit_repository: OrganisationUnitRepository) -> None:
        self._unit_repo = unit_repository

    async def execute(self) -> list[UnitTypeDTO]:
        unit_types = await self._unit_repo.list_unit_types()
        return [UnitTypeDTO.from_model(ut) for ut in unit_types]
