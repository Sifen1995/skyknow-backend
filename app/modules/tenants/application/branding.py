import re
from pathlib import Path

from app.modules.tenants.application.dtos import (
    TenantBrandingResult,
    UpdateTenantBrandingInput,
)
from app.modules.tenants.application.errors import (
    InvalidTenantInputError,
    TenantNotFoundError,
)
from app.modules.tenants.domain.repository import TenantRepository

HEX_COLOR_PATTERN = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")

ALLOWED_MIME_TYPES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/svg+xml": ".svg",
    "image/webp": ".webp",
}

MAX_LOGO_FILE_SIZE_BYTES = 2 * 1024 * 1024  # 2MB


class GetTenantBranding:
    def __init__(self, tenant_repository: TenantRepository) -> None:
        self._tenant_repo = tenant_repository

    async def execute(self, identifier: str) -> TenantBrandingResult:
        clean_identifier = identifier.strip().lower()
        tenant = await self._tenant_repo.get_by_subdomain_or_custom_domain(
            clean_identifier
        )
        if tenant is None or tenant.status != "active":
            raise TenantNotFoundError(f"Tenant '{identifier}' was not found.")

        return TenantBrandingResult(
            name=tenant.name,
            subdomain=tenant.subdomain,
            custom_domain=tenant.custom_domain,
            primary_color=tenant.primary_color,
            secondary_color=tenant.secondary_color,
            logo_url=tenant.logo_url,
        )


class UpdateTenantBranding:
    """Use case allowing a tenant administrator to partially update brand colors."""

    def __init__(self, tenant_repository: TenantRepository) -> None:
        self._tenant_repo = tenant_repository

    async def execute(
        self,
        identifier: str,
        input_dto: UpdateTenantBrandingInput,
    ) -> TenantBrandingResult:
        clean_identifier = identifier.strip().lower()
        tenant = await self._tenant_repo.get_by_subdomain_or_custom_domain(
            clean_identifier
        )
        if tenant is None or tenant.status != "active":
            raise TenantNotFoundError(f"Tenant '{identifier}' was not found.")

        primary_color: str | None = None
        if input_dto.primary_color is not None:
            clean_primary = input_dto.primary_color.strip()
            if not HEX_COLOR_PATTERN.match(clean_primary):
                raise InvalidTenantInputError(
                    f"Primary color '{clean_primary}' is invalid. Must be a valid hex color code (e.g. #1E40AF)."
                )
            primary_color = clean_primary

        secondary_color: str | None = None
        if input_dto.secondary_color is not None:
            clean_secondary = input_dto.secondary_color.strip()
            if not HEX_COLOR_PATTERN.match(clean_secondary):
                raise InvalidTenantInputError(
                    f"Secondary color '{clean_secondary}' is invalid. Must be a valid hex color code (e.g. #F59E0B)."
                )
            secondary_color = clean_secondary

        updated_tenant = await self._tenant_repo.update_tenant_branding(
            subdomain=tenant.subdomain,
            primary_color=primary_color,
            secondary_color=secondary_color,
        )
        if updated_tenant is None:
            raise TenantNotFoundError(f"Tenant '{identifier}' was not found.")

        return TenantBrandingResult(
            name=updated_tenant.name,
            subdomain=updated_tenant.subdomain,
            custom_domain=updated_tenant.custom_domain,
            primary_color=updated_tenant.primary_color,
            secondary_color=updated_tenant.secondary_color,
            logo_url=updated_tenant.logo_url,
        )


class UploadTenantLogo:
    def __init__(
        self,
        tenant_repository: TenantRepository,
        assets_storage_dir: str,
        assets_public_url_prefix: str,
    ) -> None:
        self._tenant_repo = tenant_repository
        self._assets_storage_dir = Path(assets_storage_dir)
        self._assets_public_url_prefix = assets_public_url_prefix.rstrip("/")

    async def execute(
        self,
        *,
        subdomain: str,
        file_bytes: bytes,
        content_type: str | None,
        filename: str | None = None,
    ) -> str:
        clean_subdomain = subdomain.strip().lower()
        tenant = await self._tenant_repo.get_by_subdomain(clean_subdomain)
        if tenant is None:
            raise TenantNotFoundError(
                f"Tenant with subdomain '{subdomain}' was not found."
            )

        if not file_bytes:
            raise InvalidTenantInputError("Uploaded logo file is empty.")

        if len(file_bytes) > MAX_LOGO_FILE_SIZE_BYTES:
            raise InvalidTenantInputError(
                "Logo file exceeds the maximum allowed size of 2MB."
            )

        normalized_content_type = (content_type or "").lower().split(";")[0].strip()
        ext = ALLOWED_MIME_TYPES.get(normalized_content_type)
        if not ext and filename:
            suffix = Path(filename).suffix.lower()
            if suffix in (".png", ".jpg", ".jpeg", ".svg", ".webp"):
                ext = suffix

        if not ext:
            raise InvalidTenantInputError(
                "Invalid image format. Allowed formats are PNG, JPEG, SVG, and WebP."
            )

        tenant_asset_dir = self._assets_storage_dir / "tenants" / clean_subdomain
        tenant_asset_dir.mkdir(parents=True, exist_ok=True)

        target_file_path = tenant_asset_dir / f"logo{ext}"
        target_file_path.write_bytes(file_bytes)

        public_logo_url = (
            f"{self._assets_public_url_prefix}/tenants/{clean_subdomain}/logo{ext}"
        )

        await self._tenant_repo.update_tenant_logo_url(
            subdomain=clean_subdomain,
            logo_url=public_logo_url,
        )

        return public_logo_url
