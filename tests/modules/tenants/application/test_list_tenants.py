from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.modules.tenants.application.list_tenants import ListTenants
from app.modules.tenants.domain.models import Tenant


class FakeTenantRepository:
    def __init__(self, tenants: list[Tenant] | None = None) -> None:
        self.tenants = tenants or []

    async def list_all(self) -> list[Tenant]:
        return self.tenants


@pytest.mark.asyncio
async def test_list_tenants_returns_all_tenants_with_schema_names() -> None:
    now = datetime.now(UTC)
    tenant1 = Tenant(
        id=uuid4(),
        name="CBE",
        subdomain="cbe",
        custom_domain="portal.cbe.et",
        hosting_mode="shared",
        primary_color="#81197F",
        logo_url="/assets/tenants/cbe/logo.png",
        status="active",
        created_at=now,
        updated_at=now,
    )
    tenant2 = Tenant(
        id=uuid4(),
        name="Awash Bank",
        subdomain="awash-bank",
        custom_domain=None,
        hosting_mode="shared",
        primary_color="#0055A5",
        logo_url=None,
        status="active",
        created_at=now,
        updated_at=now,
    )
    repo = FakeTenantRepository([tenant1, tenant2])
    use_case = ListTenants(tenant_repository=repo)  # type: ignore[arg-type]

    results = await use_case.execute()

    assert len(results) == 2
    assert results[0].subdomain == "cbe"
    assert results[0].schema_name == "tenant_cbe"
    assert results[0].custom_domain == "portal.cbe.et"
    assert results[1].subdomain == "awash-bank"
    assert results[1].schema_name == "tenant_awash_bank"


@pytest.mark.asyncio
async def test_list_tenants_empty() -> None:
    repo = FakeTenantRepository([])
    use_case = ListTenants(tenant_repository=repo)  # type: ignore[arg-type]

    results = await use_case.execute()

    assert results == []
