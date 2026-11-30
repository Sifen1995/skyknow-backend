from app.modules.identity.application.dtos import OrganisationUnitDetailDTO
from app.modules.identity.domain.repository import OrganisationUnitRepository


class ListOrganisationUnits:
    """Use case to retrieve all organisation units with their associated unit type."""

    def __init__(self, unit_repository: OrganisationUnitRepository) -> None:
        self._unit_repo = unit_repository

    async def execute(self) -> list[OrganisationUnitDetailDTO]:
        units = await self._unit_repo.list_all()
        return [OrganisationUnitDetailDTO.from_model(u) for u in units]
