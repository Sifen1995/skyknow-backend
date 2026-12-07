from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.tenants.application.branding import (
    UpdateTenantBranding,
)
from app.modules.tenants.application.dtos import (
    TenantBrandingResult,
    UpdateTenantBrandingInput,
)
from app.modules.tenants.application.errors import (
    InvalidTenantInputError,
    TenantNotFoundError,
)
from app.modules.tenants.domain.models import Tenant
from app.modules.tenants.domain.repository import TenantRepository


@pytest.fixture
def mock_tenant_repo() -> AsyncMock:
    return AsyncMock(spec=TenantRepository)


@pytest.mark.asyncio
async def test_update_tenant_branding_secondary_color_only(
    mock_tenant_repo: AsyncMock,
) -> None:
    tenant = Tenant(
        id=uuid4(),
        name="Acme Corp",
        subdomain="acme",
        custom_domain=None,
        hosting_mode="shared",
        primary_color="#1E40AF",
        secondary_color=None,
        logo_url="https://assets.acme.com/logo.png",
        status="active",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    mock_tenant_repo.get_by_subdomain_or_custom_domain.return_value = tenant

    updated_tenant = Tenant(
        id=tenant.id,
        name=tenant.name,
        subdomain=tenant.subdomain,
        custom_domain=tenant.custom_domain,
        hosting_mode=tenant.hosting_mode,
        primary_color=tenant.primary_color,
        secondary_color="#F59E0B",
        logo_url=tenant.logo_url,
        status="active",
        created_at=tenant.created_at,
        updated_at=datetime.now(UTC),
    )
    mock_tenant_repo.update_tenant_branding.return_value = updated_tenant

    use_case = UpdateTenantBranding(mock_tenant_repo)
    result = await use_case.execute(
        "acme",
        UpdateTenantBrandingInput(secondary_color="#F59E0B"),
    )

    assert isinstance(result, TenantBrandingResult)
    assert result.subdomain == "acme"
    assert result.primary_color == "#1E40AF"
    assert result.secondary_color == "#F59E0B"
    mock_tenant_repo.update_tenant_branding.assert_awaited_once_with(
        subdomain="acme",
        primary_color=None,
        secondary_color="#F59E0B",
    )


@pytest.mark.asyncio
async def test_update_tenant_branding_both_colors(
    mock_tenant_repo: AsyncMock,
) -> None:
    tenant = Tenant(
        id=uuid4(),
        name="Acme Corp",
        subdomain="acme",
        custom_domain=None,
        hosting_mode="shared",
        primary_color="#1E40AF",
        secondary_color="#F59E0B",
        logo_url=None,
        status="active",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    mock_tenant_repo.get_by_subdomain_or_custom_domain.return_value = tenant

    updated_tenant = Tenant(
        id=tenant.id,
        name=tenant.name,
        subdomain=tenant.subdomain,
        custom_domain=tenant.custom_domain,
        hosting_mode=tenant.hosting_mode,
        primary_color="#10B981",
        secondary_color="#6366F1",
        logo_url=None,
        status="active",
        created_at=tenant.created_at,
        updated_at=datetime.now(UTC),
    )
    mock_tenant_repo.update_tenant_branding.return_value = updated_tenant

    use_case = UpdateTenantBranding(mock_tenant_repo)
    result = await use_case.execute(
        "acme",
        UpdateTenantBrandingInput(
            primary_color="#10B981",
            secondary_color="#6366F1",
        ),
    )

    assert result.primary_color == "#10B981"
    assert result.secondary_color == "#6366F1"


@pytest.mark.asyncio
async def test_update_tenant_branding_invalid_secondary_color_hex(
    mock_tenant_repo: AsyncMock,
) -> None:
    tenant = Tenant(
        id=uuid4(),
        name="Acme Corp",
        subdomain="acme",
        status="active",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    mock_tenant_repo.get_by_subdomain_or_custom_domain.return_value = tenant

    use_case = UpdateTenantBranding(mock_tenant_repo)
    with pytest.raises(
        InvalidTenantInputError, match="Secondary color 'red' is invalid"
    ):
        await use_case.execute(
            "acme",
            UpdateTenantBrandingInput(secondary_color="red"),
        )


@pytest.mark.asyncio
async def test_update_tenant_branding_invalid_primary_color_hex(
    mock_tenant_repo: AsyncMock,
) -> None:
    tenant = Tenant(
        id=uuid4(),
        name="Acme Corp",
        subdomain="acme",
        status="active",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    mock_tenant_repo.get_by_subdomain_or_custom_domain.return_value = tenant

    use_case = UpdateTenantBranding(mock_tenant_repo)
    with pytest.raises(
        InvalidTenantInputError, match="Primary color 'not_a_color' is invalid"
    ):
        await use_case.execute(
            "acme",
            UpdateTenantBrandingInput(primary_color="not_a_color"),
        )


@pytest.mark.asyncio
async def test_update_tenant_branding_tenant_not_found(
    mock_tenant_repo: AsyncMock,
) -> None:
    mock_tenant_repo.get_by_subdomain_or_custom_domain.return_value = None

    use_case = UpdateTenantBranding(mock_tenant_repo)
    with pytest.raises(TenantNotFoundError, match="was not found"):
        await use_case.execute(
            "nonexistent",
            UpdateTenantBrandingInput(secondary_color="#F59E0B"),
        )
