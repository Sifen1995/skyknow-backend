import pytest
from fastapi.testclient import TestClient

from app.composition.tenants import (
    get_update_tenant_branding_use_case,
)
from app.main import app
from app.modules.tenants.application.dtos import (
    TenantBrandingResult,
    UpdateTenantBrandingInput,
)
from app.modules.tenants.application.errors import (
    TenantNotFoundError,
)
from app.routers.security import (
    AuthenticatedUser,
    require_authenticated_user,
    require_trusted_origin,
)


class FakeGetTenantBranding:
    def __init__(self, result: TenantBrandingResult | None = None) -> None:
        self.result = result

    async def execute(self, identifier: str) -> TenantBrandingResult:
        if self.result is None:
            raise TenantNotFoundError(f"Tenant '{identifier}' was not found.")
        return self.result


class FakeUpdateTenantBranding:
    def __init__(
        self,
        result: TenantBrandingResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.last_identifier: str | None = None
        self.last_input: UpdateTenantBrandingInput | None = None

    async def execute(
        self,
        identifier: str,
        input_dto: UpdateTenantBrandingInput,
    ) -> TenantBrandingResult:
        self.last_identifier = identifier
        self.last_input = input_dto
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


@pytest.fixture
def mock_admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(user_id="11111111-1111-1111-1111-111111111111")


def test_update_tenant_branding_endpoint_success(
    mock_admin_user: AuthenticatedUser,
) -> None:
    mock_result = TenantBrandingResult(
        name="Commercial Bank of Ethiopia",
        subdomain="cbe",
        custom_domain=None,
        primary_color="#1E40AF",
        secondary_color="#F59E0B",
        logo_url="https://assets.cbe.et/logo.png",
    )
    fake_use_case = FakeUpdateTenantBranding(result=mock_result)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[get_update_tenant_branding_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            response = client.patch(
                "/api/v1/tenants/branding",
                json={
                    "primary_color": "#1E40AF",
                    "secondary_color": "#F59E0B",
                },
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 200
            data = response.json()
            assert data["name"] == "Commercial Bank of Ethiopia"
            assert data["subdomain"] == "cbe"
            assert data["primary_color"] == "#1E40AF"
            assert data["secondary_color"] == "#F59E0B"
            assert data["logo_url"] == "https://assets.cbe.et/logo.png"

            assert fake_use_case.last_identifier == "cbe"
            assert fake_use_case.last_input is not None
            assert fake_use_case.last_input.primary_color == "#1E40AF"
            assert fake_use_case.last_input.secondary_color == "#F59E0B"
    finally:
        app.dependency_overrides.clear()


def test_update_tenant_branding_alias_endpoint_success(
    mock_admin_user: AuthenticatedUser,
) -> None:
    mock_result = TenantBrandingResult(
        name="Commercial Bank of Ethiopia",
        subdomain="cbe",
        custom_domain=None,
        primary_color="#1E40AF",
        secondary_color="#10B981",
        logo_url=None,
    )
    fake_use_case = FakeUpdateTenantBranding(result=mock_result)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[get_update_tenant_branding_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            response = client.patch(
                "/api/v1/tenants/branding/cbe",
                json={"secondary_color": "#10B981"},
                headers={
                    "Authorization": "Bearer mock-token",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 200
            data = response.json()
            assert data["secondary_color"] == "#10B981"
            assert fake_use_case.last_identifier == "cbe"
    finally:
        app.dependency_overrides.clear()


def test_update_tenant_branding_invalid_hex_format(
    mock_admin_user: AuthenticatedUser,
) -> None:
    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user

    try:
        with TestClient(app) as client:
            response = client.patch(
                "/api/v1/tenants/branding",
                json={"secondary_color": "not_hex"},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_update_tenant_branding_tenant_not_found(
    mock_admin_user: AuthenticatedUser,
) -> None:
    fake_use_case = FakeUpdateTenantBranding(
        error=TenantNotFoundError("Tenant 'nonexistent' was not found.")
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[get_update_tenant_branding_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            response = client.patch(
                "/api/v1/tenants/branding",
                json={"secondary_color": "#F59E0B"},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "nonexistent",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "tenant_not_found"
    finally:
        app.dependency_overrides.clear()


def test_update_tenant_branding_unauthenticated() -> None:
    app.dependency_overrides[require_trusted_origin] = lambda: None

    try:
        with TestClient(app) as client:
            response = client.patch(
                "/api/v1/tenants/branding",
                json={"secondary_color": "#F59E0B"},
                headers={"X-Tenant-Subdomain": "cbe"},
            )
            assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()
