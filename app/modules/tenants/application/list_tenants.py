from app.modules.tenants.application.dtos import TenantDetailDTO
from app.modules.tenants.domain.repository import TenantRepository


class ListTenants:
    """Use case for listing all tenants in the platform for superadmin management."""

    def __init__(self, tenant_repository: TenantRepository) -> None:
        self._tenant_repo = tenant_repository

    async def execute(self) -> list[TenantDetailDTO]:
        tenants = await self._tenant_repo.list_all()
        return [
            TenantDetailDTO(
                id=tenant.id,
                name=tenant.name,
                subdomain=tenant.subdomain,
                schema_name=tenant.schema_name,
                custom_domain=tenant.custom_domain,
                hosting_mode=tenant.hosting_mode,
                primary_color=tenant.primary_color,
                logo_url=tenant.logo_url,
                status=tenant.status,
                created_at=tenant.created_at,
                updated_at=tenant.updated_at,
            )
            for tenant in tenants
        ]
