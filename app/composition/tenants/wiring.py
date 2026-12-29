from typing import Annotated

from fastapi import Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.composition.database import get_db
from app.composition.redis import get_redis
from app.config import settings
from app.modules.tenants.application.branding import (
    GetTenantBranding,
    UpdateTenantBranding,
    UploadTenantLogo,
)
from app.modules.tenants.application.tenants import (
    DeleteTenant,
    ListTenants,
    ProvisionTenant,
)
from app.modules.tenants.infrastructure.provisioning import (
    PostgresTenantSchemaProvisioner,
)
from app.modules.tenants.infrastructure.tenants import (
    RedisTenantCacheCleaner,
    SqlAlchemyTenantRepository,
)


def get_provision_tenant_use_case(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> ProvisionTenant:
    return ProvisionTenant(
        tenant_repository=SqlAlchemyTenantRepository(session),
        schema_provisioner=PostgresTenantSchemaProvisioner(session),
    )


def get_tenant_branding_use_case(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> GetTenantBranding:
    return GetTenantBranding(
        tenant_repository=SqlAlchemyTenantRepository(session),
    )


def get_update_tenant_branding_use_case(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> UpdateTenantBranding:
    return UpdateTenantBranding(
        tenant_repository=SqlAlchemyTenantRepository(session),
    )


def get_upload_tenant_logo_use_case(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> UploadTenantLogo:
    return UploadTenantLogo(
        tenant_repository=SqlAlchemyTenantRepository(session),
        assets_storage_dir=settings.ASSETS_STORAGE_DIR,
        assets_public_url_prefix=settings.ASSETS_PUBLIC_URL_PREFIX,
    )


def get_delete_tenant_use_case(
    session: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> DeleteTenant:
    return DeleteTenant(
        tenant_repository=SqlAlchemyTenantRepository(session),
        schema_provisioner=PostgresTenantSchemaProvisioner(session),
        assets_storage_dir=settings.ASSETS_STORAGE_DIR,
        cache_cleaner=RedisTenantCacheCleaner(redis),
    )


def get_list_tenants_use_case(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> ListTenants:
    return ListTenants(
        tenant_repository=SqlAlchemyTenantRepository(session),
    )
