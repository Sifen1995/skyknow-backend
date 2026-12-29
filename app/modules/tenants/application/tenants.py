import logging
import re
import shutil
from pathlib import Path

from app.modules.tenants.application.dtos import (
    ProvisionTenantInput,
    ProvisionTenantResult,
    TenantDetailDTO,
)
from app.modules.tenants.application.errors import (
    CustomDomainAlreadyExistsError,
    InvalidSubdomainError,
    InvalidTenantInputError,
    SubdomainAlreadyExistsError,
    TenantNotFoundError,
)
from app.modules.tenants.domain.repository import (
    TenantCacheCleaner,
    TenantRepository,
    TenantSchemaProvisioner,
)

logger = logging.getLogger(__name__)

RESERVED_SUBDOMAINS = {
    "api",
    "admin",
    "public",
    "app",
    "www",
    "localhost",
    "system",
    "auth",
    "mail",
    "status",
}

SUBDOMAIN_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
HEX_COLOR_PATTERN = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


class ProvisionTenant:
    def __init__(
        self,
        tenant_repository: TenantRepository,
        schema_provisioner: TenantSchemaProvisioner,
    ) -> None:
        self._tenant_repo = tenant_repository
        self._schema_provisioner = schema_provisioner

    async def execute(self, input_dto: ProvisionTenantInput) -> ProvisionTenantResult:
        subdomain = input_dto.subdomain.strip().lower()
        if not subdomain or not SUBDOMAIN_PATTERN.match(subdomain):
            raise InvalidSubdomainError(
                f"Subdomain '{subdomain}' is invalid. Must be lowercase alphanumeric (hyphens allowed), 2-63 characters."
            )

        if subdomain in RESERVED_SUBDOMAINS:
            raise InvalidSubdomainError(
                f"Subdomain '{subdomain}' is reserved and cannot be used."
            )

        admin_email = input_dto.admin_email.strip().lower()
        if not admin_email or "@" not in admin_email:
            raise InvalidTenantInputError("A valid administrator email is required.")

        admin_name = input_dto.admin_name.strip()
        if not admin_name:
            raise InvalidTenantInputError("Administrator name cannot be empty.")

        custom_domain = (
            input_dto.custom_domain.strip().lower() if input_dto.custom_domain else None
        )

        primary_color = (
            input_dto.primary_color.strip() if input_dto.primary_color else None
        )
        if primary_color and not HEX_COLOR_PATTERN.match(primary_color):
            raise InvalidTenantInputError(
                f"Primary color '{primary_color}' is invalid. Must be a valid hex color code (e.g. #1E40AF)."
            )

        secondary_color = (
            input_dto.secondary_color.strip() if input_dto.secondary_color else None
        )
        if secondary_color and not HEX_COLOR_PATTERN.match(secondary_color):
            raise InvalidTenantInputError(
                f"Secondary color '{secondary_color}' is invalid. Must be a valid hex color code (e.g. #F59E0B)."
            )

        logo_url = input_dto.logo_url.strip() if input_dto.logo_url else None

        # Check uniqueness in public registry
        existing_subdomain = await self._tenant_repo.get_by_subdomain(subdomain)
        if existing_subdomain is not None:
            raise SubdomainAlreadyExistsError(
                f"A tenant with subdomain '{subdomain}' already exists."
            )

        if custom_domain:
            existing_custom = await self._tenant_repo.get_by_custom_domain(
                custom_domain
            )
            if existing_custom is not None:
                raise CustomDomainAlreadyExistsError(
                    f"A tenant with custom domain '{custom_domain}' already exists."
                )

        tenant_name = (
            input_dto.name.strip()
            if input_dto.name and input_dto.name.strip()
            else subdomain.replace("_", " ").replace("-", " ").title()
        )

        # 1. Register in public.tenants
        tenant = await self._tenant_repo.create_tenant(
            name=tenant_name,
            subdomain=subdomain,
            custom_domain=custom_domain,
            hosting_mode=input_dto.hosting_mode,
            primary_color=primary_color,
            secondary_color=secondary_color,
            logo_url=logo_url,
        )

        # 2. Provision dedicated schema, DDL, and initial admin user
        clean_subdomain = re.sub(r"[^a-z0-9]", "_", subdomain).strip("_")
        schema_name = f"tenant_{clean_subdomain}"

        admin_user_id = await self._schema_provisioner.provision_schema(
            subdomain=subdomain,
            admin_name=admin_name,
            admin_email=admin_email,
            temporary_password=input_dto.temporary_password,
        )

        return ProvisionTenantResult(
            tenant_id=tenant.id,
            name=tenant.name,
            subdomain=tenant.subdomain,
            schema_name=schema_name,
            custom_domain=tenant.custom_domain,
            hosting_mode=tenant.hosting_mode,
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            admin_name=admin_name,
            primary_color=tenant.primary_color,
            secondary_color=tenant.secondary_color,
            logo_url=tenant.logo_url,
        )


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
                secondary_color=tenant.secondary_color,
                logo_url=tenant.logo_url,
                status=tenant.status,
                created_at=tenant.created_at,
                updated_at=tenant.updated_at,
            )
            for tenant in tenants
        ]


class DeleteTenant:
    """Use case to completely delete a tenant.

    Performs:
      1. Verification of tenant existence.
      2. Dropping the dedicated PostgreSQL tenant schema (and all its tables/objects).
      3. Deleting the tenant record from public.tenants table.
      4. Deleting the uploaded logo and asset directory from disk (served by Nginx).
      5. Invalidating cached tenant keys from Redis.
    """

    def __init__(
        self,
        tenant_repository: TenantRepository,
        schema_provisioner: TenantSchemaProvisioner,
        assets_storage_dir: Path | str,
        cache_cleaner: TenantCacheCleaner | None = None,
    ) -> None:
        self._tenant_repo = tenant_repository
        self._schema_provisioner = schema_provisioner
        self._assets_storage_dir = Path(assets_storage_dir)
        self._cache_cleaner = cache_cleaner

    async def execute(self, *, subdomain: str) -> None:
        clean_subdomain = subdomain.strip().lower()
        if not clean_subdomain:
            raise InvalidSubdomainError("Subdomain must not be empty.")

        tenant = await self._tenant_repo.get_by_subdomain(clean_subdomain)
        if tenant is None:
            raise TenantNotFoundError(f"Tenant '{clean_subdomain}' was not found.")

        # 1. Drop the dedicated tenant schema in PostgreSQL
        await self._schema_provisioner.drop_schema(subdomain=clean_subdomain)

        # 2. Delete the tenant row from public.tenants
        await self._tenant_repo.delete_tenant(subdomain=clean_subdomain)

        # 3. Delete uploaded logo and tenant asset directory from disk (served by Nginx)
        tenant_asset_dir = self._assets_storage_dir / "tenants" / clean_subdomain
        if tenant_asset_dir.exists():
            try:
                shutil.rmtree(tenant_asset_dir, ignore_errors=True)
                logger.info(
                    "Deleted asset directory '%s' for tenant '%s'",
                    tenant_asset_dir,
                    clean_subdomain,
                )
            except OSError as exc:
                logger.warning(
                    "Failed to delete asset directory '%s': %s",
                    tenant_asset_dir,
                    exc,
                )

        # 4. Invalidate Redis cache if cleaner is configured
        if self._cache_cleaner is not None:
            await self._cache_cleaner.clear_tenant_cache(subdomain=clean_subdomain)
