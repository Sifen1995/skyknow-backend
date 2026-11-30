from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.composition.tenants import get_list_tenants_use_case
from app.main import app
from app.modules.tenants.application.dtos import TenantDetailDTO
from app.routers.security import (
    AuthenticatedPlatformAdmin,
    require_authenticated_platform_admin,
    require_trusted_origin,
)


class FakeListTenants:
    def __init__(self, tenants: list[TenantDetailDTO]) -> None:
        self.tenants = tenants

    async def execute(self) -> list[TenantDetailDTO]:
        return self.tenants


@pytest.fixture
def mock_admin_user() -> AuthenticatedPlatformAdmin:
    return AuthenticatedPlatformAdmin(admin_id=str(uuid4()))


def test_list_tenants_endpoint_success(
    mock_admin_user: AuthenticatedPlatformAdmin,
) -> None:
    now = datetime.now(UTC)
    mock_dto = TenantDetailDTO(
        id=uuid4(),
        name="Commercial Bank of Ethiopia",
        subdomain="cbe",
        schema_name="tenant_cbe",
        custom_domain=None,
        hosting_mode="shared",
        primary_color="#81197F",
        logo_url="/assets/tenants/cbe/logo.png",
        status="active",
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeListTenants([mock_dto])

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_platform_admin] = lambda: (
        mock_admin_user
    )
    app.dependency_overrides[get_list_tenants_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/platform-admin/tenants",
            headers={"Origin": "http://localhost:8000"},
        )

        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list)
        assert len(data) == 1
        assert data[0]["subdomain"] == "cbe"
        assert data[0]["schema_name"] == "tenant_cbe"
        assert data[0]["primary_color"] == "#81197F"
    finally:
        app.dependency_overrides.clear()
