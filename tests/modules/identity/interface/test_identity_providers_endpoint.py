from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_complete_onboarding_use_case,
    get_create_identity_provider_use_case,
    get_delete_identity_provider_use_case,
    get_exchange_oidc_code_use_case,
    get_handle_oidc_callback_use_case,
    get_initiate_oidc_login_use_case,
    get_list_identity_providers_use_case,
    get_list_public_sso_providers_use_case,
    get_tenant_context,
    get_test_oidc_discovery_use_case,
    get_update_identity_provider_use_case,
)
from app.main import app
from app.modules.identity.application.dtos import (
    CreateIdentityProviderInput,
    CurrentUserContext,
    DeleteIdentityProviderResult,
    IdPDetailDTO,
    OIDCExchangeResult,
    OIDCTestResult,
    PublicSSOProviderDTO,
    TenantLoginResult,
    TenantUserProfile,
    UpdateIdentityProviderInput,
)
from app.modules.identity.application.errors import (
    IdentityProviderAlreadyExistsError,
    IdentityProviderInUseError,
    IdentityProviderNotFoundError,
    OIDCCallbackError,
    OIDCExchangeError,
    OnboardingAlreadyCompletedError,
    OrganisationUnitNotFoundError,
)
from app.modules.identity.permissions import Permission
from app.routers.security import (
    AuthenticatedUser,
    get_current_user,
    require_authenticated_user,
    require_trusted_origin,
)


class FakeListIdentityProviders:
    def __init__(self, result: list[IdPDetailDTO] | None = None) -> None:
        self.result = result if result is not None else []

    async def execute(self) -> list[IdPDetailDTO]:
        return self.result


class FakeCreateIdentityProvider:
    def __init__(
        self,
        result: IdPDetailDTO | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[CreateIdentityProviderInput, UUID]] = []

    async def execute(
        self,
        input_dto: CreateIdentityProviderInput,
        *,
        actor_admin_id: UUID,
    ) -> IdPDetailDTO:
        self.calls.append((input_dto, actor_admin_id))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def test_list_identity_providers_endpoint_success() -> None:
    now = datetime.now(UTC)
    idp_local = IdPDetailDTO(
        id=uuid4(),
        name="Local Authentication",
        type="standalone",
        settings={},
        auto_login_enabled=False,
        is_active=True,
        enforce_sso=False,
        created_at=now,
        updated_at=now,
    )
    idp_oidc = IdPDetailDTO(
        id=uuid4(),
        name="Keycloak SSO",
        type="oidc",
        settings={
            "issuer_url": "https://sso.example.com/realms/main",
            "client_id": "skyknow-web",
            "has_client_secret": True,
            "scopes": "openid profile email",
            "groups_claim": "groups",
        },
        auto_login_enabled=True,
        is_active=True,
        enforce_sso=False,
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeListIdentityProviders([idp_local, idp_oidc])

    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_list_identity_providers_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/admin/identity-providers",
            headers={"X-Tenant-Subdomain": "cbe"},
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2

        assert data[0]["name"] == "Local Authentication"
        assert data[0]["type"] == "standalone"
        assert data[0]["settings"] == {}

        assert data[1]["name"] == "Keycloak SSO"
        assert data[1]["type"] == "oidc"
        assert (
            data[1]["settings"]["issuer_url"] == "https://sso.example.com/realms/main"
        )
        assert data[1]["settings"]["client_id"] == "skyknow-web"
        assert data[1]["settings"]["has_client_secret"] is True
        assert "client_secret" not in data[1]["settings"]
        assert "client_secret_enc" not in data[1]["settings"]
        assert "client_secret_encrypted" not in data[1]["settings"]
    finally:
        app.dependency_overrides.clear()


def test_list_identity_providers_endpoint_requires_auth() -> None:
    app.dependency_overrides.clear()
    client = TestClient(app)
    response = client.get(
        "/api/v1/admin/identity-providers",
        headers={"X-Tenant-Subdomain": "cbe"},
    )
    assert response.status_code == 401


def test_create_identity_provider_endpoint_success() -> None:
    now = datetime.now(UTC)
    actor_id = uuid4()
    created_dto = IdPDetailDTO(
        id=uuid4(),
        name="Okta SSO",
        type="oidc",
        settings={
            "issuer_url": "https://company.okta.com/oauth2/default",
            "client_id": "okta-client",
            "has_client_secret": True,
            "scopes": "openid profile email",
            "groups_claim": "groups",
        },
        auto_login_enabled=False,
        is_active=True,
        enforce_sso=True,
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeCreateIdentityProvider(result=created_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=actor_id,
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(actor_id)
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_create_identity_provider_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/admin/identity-providers",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
            json={
                "name": "Okta SSO",
                "type": "oidc",
                "settings": {
                    "issuer_url": "https://company.okta.com/oauth2/default",
                    "client_id": "okta-client",
                    "client_secret": "raw-secret-123",
                },
                "auto_login_enabled": False,
                "is_active": True,
                "enforce_sso": True,
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Okta SSO"
        assert data["type"] == "oidc"
        assert data["enforce_sso"] is True
        assert data["settings"]["has_client_secret"] is True
        assert "client_secret" not in data["settings"]
        assert "client_secret_encrypted" not in data["settings"]
        assert len(fake_use_case.calls) == 1
        assert fake_use_case.calls[0][0].settings.client_secret == "raw-secret-123"
        assert fake_use_case.calls[0][1] == actor_id
    finally:
        app.dependency_overrides.clear()


def test_create_identity_provider_endpoint_conflict_returns_409() -> None:
    fake_use_case = FakeCreateIdentityProvider(
        error=IdentityProviderAlreadyExistsError(
            "An identity provider named 'Okta SSO' already exists."
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_create_identity_provider_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/admin/identity-providers",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
            json={
                "name": "Okta SSO",
                "type": "oidc",
                "settings": {
                    "issuer_url": "https://company.okta.com/oauth2/default",
                    "client_id": "okta-client",
                },
            },
        )
        assert response.status_code == 409
    finally:
        app.dependency_overrides.clear()


class FakeTestOIDCDiscovery:
    def __init__(self, result: OIDCTestResult) -> None:
        self.result = result
        self.calls: list[str] = []

    async def test_oidc_discovery(self, issuer_url: str) -> OIDCTestResult:
        self.calls.append(issuer_url)
        return self.result


def test_oidc_discovery_endpoint_success() -> None:
    fake_use_case = FakeTestOIDCDiscovery(
        OIDCTestResult(
            valid=True,
            issuer="https://company.okta.com/oauth2/default",
            authorization_endpoint="https://company.okta.com/oauth2/default/v1/authorize",
            token_endpoint="https://company.okta.com/oauth2/default/v1/token",
            jwks_uri="https://company.okta.com/oauth2/default/v1/keys",
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_test_oidc_discovery_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/admin/identity-providers/test-oidc",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
            json={"issuer_url": "https://company.okta.com/oauth2/default"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True
        assert data["issuer"] == "https://company.okta.com/oauth2/default"
        assert (
            data["authorization_endpoint"]
            == "https://company.okta.com/oauth2/default/v1/authorize"
        )
        assert (
            data["token_endpoint"] == "https://company.okta.com/oauth2/default/v1/token"
        )
        assert data["jwks_uri"] == "https://company.okta.com/oauth2/default/v1/keys"
        assert data["error"] is None
    finally:
        app.dependency_overrides.clear()


class FakeUpdateIdentityProvider:
    def __init__(
        self,
        result: IdPDetailDTO | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[UUID, UpdateIdentityProviderInput, UUID]] = []

    async def execute(
        self,
        idp_id: UUID,
        input_dto: UpdateIdentityProviderInput,
        *,
        actor_admin_id: UUID,
    ) -> IdPDetailDTO:
        self.calls.append((idp_id, input_dto, actor_admin_id))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class FakeDeleteIdentityProvider:
    def __init__(
        self,
        result: DeleteIdentityProviderResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error

    async def execute(
        self,
        idp_id: UUID,
        *,
        actor_admin_id: UUID,
    ) -> DeleteIdentityProviderResult:
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def test_update_identity_provider_endpoint_success() -> None:
    now = datetime.now(UTC)
    idp_id = uuid4()
    updated_dto = IdPDetailDTO(
        id=idp_id,
        name="Okta Updated",
        type="oidc",
        settings={
            "issuer_url": "https://company.okta.com/oauth2/default",
            "client_id": "okta-client",
            "has_client_secret": True,
            "scopes": "openid profile email",
            "groups_claim": "groups",
        },
        auto_login_enabled=True,
        is_active=True,
        enforce_sso=True,
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeUpdateIdentityProvider(result=updated_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_update_identity_provider_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.patch(
            f"/api/v1/admin/identity-providers/{idp_id}",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
            json={
                "name": "Okta Updated",
                "settings": {
                    "issuer_url": "https://company.okta.com/oauth2/default",
                    "client_id": "okta-client",
                    "client_secret": None,
                },
                "auto_login_enabled": True,
                "enforce_sso": True,
            },
        )

        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Okta Updated"
        assert data["auto_login_enabled"] is True
        assert data["settings"]["has_client_secret"] is True
        assert fake_use_case.calls[0][1].settings is not None
        assert fake_use_case.calls[0][1].settings.client_secret is None
    finally:
        app.dependency_overrides.clear()


def test_update_identity_provider_endpoint_not_found_returns_404() -> None:
    idp_id = uuid4()
    fake_use_case = FakeUpdateIdentityProvider(
        error=IdentityProviderNotFoundError(
            f"Identity provider with id '{idp_id}' was not found."
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_update_identity_provider_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.patch(
            f"/api/v1/admin/identity-providers/{idp_id}",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
            json={"name": "Missing"},
        )
        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_delete_identity_provider_endpoint_success() -> None:
    idp_id = uuid4()
    fake_use_case = FakeDeleteIdentityProvider(
        result=DeleteIdentityProviderResult(
            id=idp_id,
            name="Okta SSO",
            message="Identity provider 'Okta SSO' successfully deleted.",
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_delete_identity_provider_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.delete(
            f"/api/v1/admin/identity-providers/{idp_id}",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == str(idp_id)
        assert data["name"] == "Okta SSO"
    finally:
        app.dependency_overrides.clear()


def test_delete_identity_provider_endpoint_in_use_returns_409() -> None:
    idp_id = uuid4()
    fake_use_case = FakeDeleteIdentityProvider(
        error=IdentityProviderInUseError(
            "Cannot delete identity provider 'Okta SSO' because user identities are linked to it."
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(uuid4())
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_delete_identity_provider_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.delete(
            f"/api/v1/admin/identity-providers/{idp_id}",
            headers={
                "X-Tenant-Subdomain": "cbe",
                "Origin": "http://localhost:8000",
            },
        )
        assert response.status_code == 409
    finally:
        app.dependency_overrides.clear()


class FakeListPublicSSOProviders:
    def __init__(self, result: list[PublicSSOProviderDTO]) -> None:
        self.result = result

    async def execute(self) -> list[PublicSSOProviderDTO]:
        return self.result


def test_list_public_sso_providers_endpoint_success() -> None:
    idp_id = uuid4()
    fake_use_case = FakeListPublicSSOProviders(
        [
            PublicSSOProviderDTO(
                id=idp_id,
                name="Okta SSO",
                type="oidc",
                auto_login_enabled=True,
                enforce_sso=False,
            )
        ]
    )

    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_list_public_sso_providers_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/auth/sso-providers",
            headers={"X-Tenant-Subdomain": "cbe"},
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert set(data[0].keys()) == {
            "id",
            "name",
            "type",
            "auto_login_enabled",
            "enforce_sso",
        }
        assert data[0]["id"] == str(idp_id)
        assert data[0]["name"] == "Okta SSO"
        assert data[0]["type"] == "oidc"
        assert data[0]["auto_login_enabled"] is True
        assert data[0]["enforce_sso"] is False
    finally:
        app.dependency_overrides.clear()


class FakeInitiateOIDCLogin:
    def __init__(self, redirect_url: str) -> None:
        self.redirect_url = redirect_url
        self.calls: list[tuple[UUID, str]] = []

    async def execute(self, *, idp_id: UUID, tenant_slug: str) -> str:
        self.calls.append((idp_id, tenant_slug))
        return self.redirect_url


def test_initiate_oidc_login_endpoint_returns_302_redirect() -> None:
    idp_id = uuid4()
    target_url = (
        "https://accounts.google.com/o/oauth2/v2/auth"
        "?client_id=cid&redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fapi%2Fv1%2Fauth%2Foidc%2Fcallback"
        "&response_type=code&scope=openid+profile+email&state=xyz&nonce=abc"
    )
    fake_use_case = FakeInitiateOIDCLogin(target_url)

    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )
    app.dependency_overrides[get_initiate_oidc_login_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.get(
            f"/api/v1/auth/oidc/login/{idp_id}",
            headers={"X-Tenant-Subdomain": "cbe"},
            follow_redirects=False,
        )

        assert response.status_code == 302
        assert response.headers["location"] == target_url
        assert fake_use_case.calls == [(idp_id, "cbe")]
    finally:
        app.dependency_overrides.clear()


class FakeHandleOIDCCallback:
    def __init__(
        self,
        redirect_url: str | None = None,
        error: Exception | None = None,
    ) -> None:
        self.redirect_url = redirect_url
        self.error = error
        self.calls: list[tuple[str, str]] = []

    async def execute(self, *, code: str, state: str) -> str:
        self.calls.append((code, state))
        if self.error is not None:
            raise self.error
        assert self.redirect_url is not None
        return self.redirect_url


def test_oidc_callback_endpoint_redirects_with_exchange_code() -> None:
    fake_use_case = FakeHandleOIDCCallback(
        redirect_url="https://app.skyknow.io/auth/sso-callback?code=exchange-xyz"
    )
    app.dependency_overrides[get_handle_oidc_callback_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/auth/oidc/callback",
            params={"code": "code-abc", "state": "state-xyz"},
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert (
            response.headers["location"]
            == "https://app.skyknow.io/auth/sso-callback?code=exchange-xyz"
        )
        assert fake_use_case.calls == [("code-abc", "state-xyz")]
    finally:
        app.dependency_overrides.clear()


def test_oidc_callback_endpoint_invalid_state_returns_401() -> None:
    fake_use_case = FakeHandleOIDCCallback(
        error=OIDCCallbackError("OIDC state is invalid, expired, or already used.")
    )
    app.dependency_overrides[get_handle_oidc_callback_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/auth/oidc/callback",
            params={"code": "code-abc", "state": "bad-state"},
        )
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()


class FakeExchangeOIDCCode:
    def __init__(
        self,
        result: OIDCExchangeResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[str] = []

    async def execute(self, *, code: str) -> OIDCExchangeResult:
        self.calls.append(code)
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def test_oidc_exchange_endpoint_success() -> None:
    user_id = uuid4()
    family_id = uuid4()
    fake_use_case = FakeExchangeOIDCCode(
        result=OIDCExchangeResult(
            login_result=TenantLoginResult(
                user=TenantUserProfile(
                    id=user_id,
                    name="Alice Kebede",
                    email="alice@cbe.et",
                    role="member",
                    organisation_unit_id=None,
                    status="active",
                    is_admin=False,
                ),
                access_token="jwt.access.token",
                refresh_token="raw-refresh-token",
                family_id=family_id,
                current_generation=1,
                expires_in=900,
            ),
            onboarding_required=True,
        )
    )
    app.dependency_overrides[get_exchange_oidc_code_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/oidc/exchange",
            json={"code": "exchange-xyz"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["access_token"] == "jwt.access.token"
        assert data["refresh_token"] == "raw-refresh-token"
        assert data["family_id"] == str(family_id)
        assert data["current_generation"] == 1
        assert data["token_type"] == "bearer"
        assert data["expires_in"] == 900
        assert data["onboarding_required"] is True
        assert data["user"]["email"] == "alice@cbe.et"
        assert fake_use_case.calls == ["exchange-xyz"]
    finally:
        app.dependency_overrides.clear()


def test_oidc_exchange_endpoint_invalid_or_reused_code_returns_400() -> None:
    fake_use_case = FakeExchangeOIDCCode(
        error=OIDCExchangeError("OIDC exchange code is invalid or expired.")
    )
    app.dependency_overrides[get_exchange_oidc_code_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/oidc/exchange",
            json={"code": "used-or-expired-code"},
        )
        assert response.status_code == 400
    finally:
        app.dependency_overrides.clear()


class FakeCompleteOnboarding:
    def __init__(
        self,
        result: TenantLoginResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[UUID, UUID, str]] = []

    async def execute(
        self, *, user_id: UUID, organisation_unit_id: UUID, subdomain: str
    ) -> TenantLoginResult:
        self.calls.append((user_id, organisation_unit_id, subdomain))
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


def test_onboarding_endpoint_success() -> None:
    user_id = uuid4()
    org_unit_id = uuid4()
    family_id = uuid4()
    fake_use_case = FakeCompleteOnboarding(
        result=TenantLoginResult(
            user=TenantUserProfile(
                id=user_id,
                name="Alice Kebede",
                email="alice@cbe.et",
                role="viewer",
                organisation_unit_id=org_unit_id,
                status="active",
                is_admin=False,
            ),
            access_token="fresh.jwt.token",
            refresh_token="fresh-refresh-token",
            family_id=family_id,
            current_generation=1,
            expires_in=900,
        )
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(user_id)
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=AsyncMock()
    )
    app.dependency_overrides[get_complete_onboarding_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/onboarding",
            json={"organisation_unit_id": str(org_unit_id)},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["access_token"] == "fresh.jwt.token"
        assert data["refresh_token"] == "fresh-refresh-token"
        assert data["onboarding_required"] is False
        assert data["user"]["organisation_unit_id"] == str(org_unit_id)
        assert data["user"]["role"] == "viewer"
        assert fake_use_case.calls == [(user_id, org_unit_id, "cbe")]
    finally:
        app.dependency_overrides.clear()


def test_onboarding_endpoint_already_completed_returns_403() -> None:
    user_id = uuid4()
    org_unit_id = uuid4()
    fake_use_case = FakeCompleteOnboarding(
        error=OnboardingAlreadyCompletedError(
            "Onboarding has already been completed for this account."
        )
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(user_id)
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=AsyncMock()
    )
    app.dependency_overrides[get_complete_onboarding_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/onboarding",
            json={"organisation_unit_id": str(org_unit_id)},
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_onboarding_endpoint_invalid_org_unit_returns_404() -> None:
    user_id = uuid4()
    org_unit_id = uuid4()
    fake_use_case = FakeCompleteOnboarding(
        error=OrganisationUnitNotFoundError("Organisation unit not found.")
    )
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(user_id)
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=AsyncMock()
    )
    app.dependency_overrides[get_complete_onboarding_use_case] = lambda: fake_use_case

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/onboarding",
            json={"organisation_unit_id": str(org_unit_id)},
        )
        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()
