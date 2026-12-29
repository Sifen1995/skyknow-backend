from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_create_organisation_unit_use_case,
    get_delete_organisation_unit_use_case,
    get_list_organisation_units_use_case,
    get_tenant_context,
)
from app.main import app
from app.modules.identity.application.dtos import (
    CreateOrganisationUnitInput,
    CurrentUserContext,
    DeleteOrganisationUnitResult,
    OrganisationUnitDetailDTO,
    OrganisationUnitDTO,
    UnitTypeSummaryDTO,
)
from app.modules.identity.application.errors import (
    OrganisationUnitAlreadyExistsError,
    OrganisationUnitHasChildrenError,
    OrganisationUnitNotFoundError,
    UnitTypeNotFoundError,
)
from app.modules.identity.permissions import Permission
from app.routers.security import (
    AuthenticatedUser,
    get_current_user,
    require_authenticated_user,
    require_tenant_admin,
    require_trusted_origin,
)


class FakeCreateOrganisationUnit:
    def __init__(
        self,
        result: OrganisationUnitDTO | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.last_input: CreateOrganisationUnitInput | None = None

    async def execute(
        self,
        input_data: CreateOrganisationUnitInput,
        *,
        actor_admin_id: object,
    ) -> OrganisationUnitDTO:
        self.last_input = input_data
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


class FakeListOrganisationUnits:
    def __init__(self, result: list[OrganisationUnitDetailDTO] | None = None) -> None:
        self.result = result if result is not None else []

    async def execute(self) -> list[OrganisationUnitDetailDTO]:
        return self.result


class FakeDeleteOrganisationUnit:
    def __init__(
        self,
        result: DeleteOrganisationUnitResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.last_unit_id: object = None

    async def execute(
        self,
        unit_id: object,
        *,
        actor_admin_id: object,
    ) -> DeleteOrganisationUnitResult:
        self.last_unit_id = unit_id
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


@pytest.fixture
def mock_admin_user() -> AuthenticatedUser:
    return AuthenticatedUser(user_id=str(uuid4()))


@pytest.fixture
def mock_tenant_context() -> TenantContext:
    return TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )


def test_create_organisation_unit_endpoint_success(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    now = datetime.now(UTC)
    unit_id = uuid4()
    unit_type_id = uuid4()
    parent_id = uuid4()

    mock_dto = OrganisationUnitDTO(
        id=unit_id,
        name="Retail Banking",
        slug="retail-banking",
        path="/headquarters/retail-banking",
        parent_id=parent_id,
        unit_type=UnitTypeSummaryDTO(
            id=unit_type_id,
            name="Branch",
            level=2,
        ),
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeCreateOrganisationUnit(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/identity/organisation-units",
            json={
                "name": "Retail Banking",
                "unit_type_id": str(unit_type_id),
                "parent_id": str(parent_id),
            },
            headers={
                "Origin": "http://localhost:7000",
                "X-Tenant-Subdomain": "cbe",
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["id"] == str(unit_id)
        assert data["name"] == "Retail Banking"
        assert data["slug"] == "retail-banking"
        assert data["path"] == "/headquarters/retail-banking"
        assert data["parent_id"] == str(parent_id)
        assert data["unit_type"]["id"] == str(unit_type_id)
        assert data["unit_type"]["name"] == "Branch"
        assert data["unit_type"]["level"] == 2
        assert "created_at" in data
        assert "updated_at" in data
    finally:
        app.dependency_overrides.clear()


def test_create_organization_unit_alias_success(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    now = datetime.now(UTC)
    unit_id = uuid4()
    unit_type_id = uuid4()

    mock_dto = OrganisationUnitDTO(
        id=unit_id,
        name="Digital Banking",
        slug="digital-banking",
        path="/digital-banking",
        parent_id=None,
        unit_type=UnitTypeSummaryDTO(
            id=unit_type_id,
            name="Division",
            level=1,
        ),
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeCreateOrganisationUnit(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/identity/organization-units",
            json={
                "name": "Digital Banking",
                "unit_type_id": str(unit_type_id),
            },
            headers={
                "Origin": "http://localhost:7000",
                "X-Tenant-Subdomain": "cbe",
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Digital Banking"
        assert data["slug"] == "digital-banking"
        assert data["unit_type"]["id"] == str(unit_type_id)
    finally:
        app.dependency_overrides.clear()


def test_create_org_unit_top_level_endpoint_success(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    now = datetime.now(UTC)
    unit_id = uuid4()
    parent_id = uuid4()
    unit_type_id = uuid4()

    mock_dto = OrganisationUnitDTO(
        id=unit_id,
        name="Bole Branch",
        slug="bole-branch",
        path="/headquarters/bole-branch",
        parent_id=parent_id,
        unit_type=UnitTypeSummaryDTO(
            id=unit_type_id,
            name="Branch",
            level=2,
        ),
        created_at=now,
        updated_at=now,
    )
    fake_use_case = FakeCreateOrganisationUnit(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/org-units",
            json={
                "name": "Bole Branch",
                "unit_type_id": str(unit_type_id),
                "parent_id": str(parent_id),
            },
            headers={
                "Origin": "http://localhost:7000",
                "Authorization": "Bearer mock-token",
                "X-Tenant-Subdomain": "cbe",
            },
        )

        assert response.status_code == 201
        data = response.json()
        assert data["id"] == str(unit_id)
        assert data["name"] == "Bole Branch"
        assert data["slug"] == "bole-branch"
        assert data["path"] == "/headquarters/bole-branch"
        assert data["parent_id"] == str(parent_id)
        assert data["unit_type"]["id"] == str(unit_type_id)
        assert data["unit_type"]["name"] == "Branch"
        assert data["unit_type"]["level"] == 2
        assert "created_at" in data
        assert "updated_at" in data

        # Verify input passed to use case
        assert fake_use_case.last_input is not None
        assert fake_use_case.last_input.name == "Bole Branch"
        assert fake_use_case.last_input.unit_type_id == unit_type_id
        assert fake_use_case.last_input.parent_id == parent_id
        assert fake_use_case.last_input.slug is None
    finally:
        app.dependency_overrides.clear()


def test_create_organisation_unit_endpoint_not_found(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    fake_use_case = FakeCreateOrganisationUnit(
        error=UnitTypeNotFoundError("Unit type not found")
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/identity/organisation-units",
            json={
                "name": "Security",
                "unit_type_id": str(uuid4()),
            },
            headers={
                "Origin": "http://localhost:7000",
                "X-Tenant-Subdomain": "cbe",
            },
        )

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "unit_type_not_found"
    finally:
        app.dependency_overrides.clear()


def test_create_organisation_unit_endpoint_conflict(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    fake_use_case = FakeCreateOrganisationUnit(
        error=OrganisationUnitAlreadyExistsError(
            "Organisation unit path already exists"
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/identity/organisation-units",
            json={
                "name": "HQ Duplicate",
                "unit_type_id": str(uuid4()),
            },
            headers={
                "Origin": "http://localhost:7000",
                "X-Tenant-Subdomain": "cbe",
            },
        )

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "organisation_unit_already_exists"
    finally:
        app.dependency_overrides.clear()


def test_list_organisation_units_endpoint_success(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ou_id = uuid4()
    ut_id = uuid4()
    mock_units = [
        OrganisationUnitDetailDTO(
            id=ou_id,
            name="Headquarters",
            slug="headquarters",
            path="/headquarters",
            parent_id=None,
            unit_type=UnitTypeSummaryDTO(
                id=ut_id,
                name="Headquarters",
                level=0,
            ),
        )
    ]
    fake_use_case = FakeListOrganisationUnits(result=mock_units)

    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_list_organisation_units_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/org-units",
            headers={
                "Authorization": "Bearer mock-token",
                "X-Tenant-Subdomain": "cbe",
            },
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["id"] == str(ou_id)
        assert data[0]["name"] == "Headquarters"
        assert data[0]["slug"] == "headquarters"
        assert data[0]["path"] == "/headquarters"
        assert data[0]["parent_id"] is None
        assert data[0]["unit_type"]["id"] == str(ut_id)
        assert data[0]["unit_type"]["name"] == "Headquarters"
        assert data[0]["unit_type"]["level"] == 0
    finally:
        app.dependency_overrides.clear()


def test_list_organisation_units_requires_authentication(
    mock_tenant_context: TenantContext,
) -> None:
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context

    try:
        client = TestClient(app)
        response = client.get(
            "/api/v1/org-units",
            headers={"X-Tenant-Subdomain": "cbe"},
        )
        assert response.status_code == 401
        assert response.json()["error"]["message"] == "Authentication required"
    finally:
        app.dependency_overrides.clear()


def test_list_organisation_units_aliases(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ou_id = uuid4()
    ut_id = uuid4()
    mock_units = [
        OrganisationUnitDetailDTO(
            id=ou_id,
            name="Headquarters",
            slug="headquarters",
            path="/headquarters",
            parent_id=None,
            unit_type=UnitTypeSummaryDTO(
                id=ut_id,
                name="Headquarters",
                level=0,
            ),
        )
    ]
    fake_use_case = FakeListOrganisationUnits(result=mock_units)

    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_list_organisation_units_use_case] = lambda: (
        fake_use_case
    )

    try:
        client = TestClient(app)
        for path in [
            "/api/v1/organization-units",
            "/api/v1/identity/org-units",
            "/api/v1/identity/organisation-units",
        ]:
            response = client.get(
                path,
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                },
            )
            assert response.status_code == 200
            assert response.json()[0]["name"] == "Headquarters"
    finally:
        app.dependency_overrides.clear()


def test_delete_organisation_unit_endpoint_success(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    unit_id = uuid4()
    unit_type_id = uuid4()
    mock_result = DeleteOrganisationUnitResult(
        id=unit_id,
        name="Bole Branch",
        deleted_unit_type_id=unit_type_id,
        message="Organisation unit 'Bole Branch' and attached unit type 'Branch' successfully deleted.",
    )
    fake_use_case = FakeDeleteOrganisationUnit(result=mock_result)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_delete_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            response = client.delete(
                f"/api/v1/org-units/{unit_id}",
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == str(unit_id)
            assert data["name"] == "Bole Branch"
            assert data["deleted_unit_type_id"] == str(unit_type_id)
            assert "successfully deleted" in data["message"]
    finally:
        app.dependency_overrides.clear()


def test_delete_organisation_unit_endpoint_not_found(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    unit_id = uuid4()
    fake_use_case = FakeDeleteOrganisationUnit(
        error=OrganisationUnitNotFoundError(
            f"Organisation unit with id '{unit_id}' was not found"
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_delete_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            response = client.delete(
                f"/api/v1/org-units/{unit_id}",
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "organisation_unit_not_found"
    finally:
        app.dependency_overrides.clear()


def test_delete_organisation_unit_endpoint_has_children(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    unit_id = uuid4()
    fake_use_case = FakeDeleteOrganisationUnit(
        error=OrganisationUnitHasChildrenError(
            "Cannot delete organisation unit because it has subordinate child units"
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_delete_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            response = client.delete(
                f"/api/v1/org-units/{unit_id}",
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "organisation_unit_has_children"
    finally:
        app.dependency_overrides.clear()


def test_delete_organisation_unit_endpoint_aliases(
    mock_admin_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    unit_id = uuid4()
    mock_result = DeleteOrganisationUnitResult(
        id=unit_id,
        name="Branch",
        deleted_unit_type_id=None,
        message="Deleted",
    )
    fake_use_case = FakeDeleteOrganisationUnit(result=mock_result)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_admin_user
    app.dependency_overrides[require_tenant_admin] = lambda: mock_admin_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_admin_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_delete_organisation_unit_use_case] = lambda: (
        fake_use_case
    )

    try:
        with TestClient(app) as client:
            for path in [
                f"/api/v1/organization-units/{unit_id}",
                f"/api/v1/identity/org-units/{unit_id}",
                f"/api/v1/identity/organisation-units/{unit_id}",
            ]:
                response = client.delete(
                    path,
                    headers={
                        "Authorization": "Bearer mock-token",
                        "X-Tenant-Subdomain": "cbe",
                        "Origin": "http://localhost:3000",
                    },
                )
                assert response.status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_delete_organisation_unit_endpoint_unauthenticated() -> None:
    unit_id = uuid4()
    app.dependency_overrides[require_trusted_origin] = lambda: None
    try:
        with TestClient(app) as client:
            response = client.delete(
                f"/api/v1/org-units/{unit_id}",
                headers={"X-Tenant-Subdomain": "cbe"},
            )
            assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_non_admin_can_list_org_units_but_cannot_mutate() -> None:
    from unittest.mock import MagicMock

    from app.config import settings
    from app.core.security import create_access_token
    from app.modules.identity.domain.enums import UserStatus
    from app.modules.identity.domain.models import Role, User

    user_id = uuid4()
    token = create_access_token(
        str(user_id),
        secret_key=settings.SECRET_KEY.get_secret_value(),
        algorithm=settings.ALGORITHM,
        expires_seconds=900,
        extra_claims={
            "tenant": "cbe",
            "role": "viewer",
            "is_admin": False,
            "email": "viewer@cbe.et",
            "org_unit_id": None,
            "onboarding_required": True,
        },
    )

    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.unique.return_value.scalar_one_or_none.return_value = User(
        id=user_id,
        name="Viewer User",
        email="viewer@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=True,
        role=Role(id=uuid4(), name="viewer", scope="own_unit"),  # type: ignore[arg-type]
    )
    mock_session.execute.return_value = mock_result

    from app.composition.redis import get_redis

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_redis] = lambda: AsyncMock()
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )
    app.dependency_overrides[get_list_organisation_units_use_case] = lambda: (
        FakeListOrganisationUnits(result=[])
    )

    try:
        client = TestClient(app)
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Tenant-Subdomain": "cbe",
        }
        get_resp = client.get("/api/v1/org-units", headers=headers)
        assert get_resp.status_code == 200
        assert get_resp.json() == []

        post_resp = client.post(
            "/api/v1/org-units",
            json={"name": "Finance", "unit_type_id": str(uuid4())},
            headers=headers,
        )
        assert post_resp.status_code == 403
    finally:
        app.dependency_overrides.clear()
