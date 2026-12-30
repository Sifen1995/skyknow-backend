from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_create_unit_type_use_case,
    get_list_unit_types_use_case,
    get_tenant_context,
    get_update_unit_type_use_case,
)
from app.main import app
from app.modules.identity.application.dtos import (
    CreateUnitTypeInput,
    CurrentUserContext,
    UnitTypeDTO,
    UpdateUnitTypeInput,
)
from app.modules.identity.application.errors import (
    UnitTypeAlreadyExistsError,
    UnitTypeNotFoundError,
)
from app.modules.identity.permissions import Permission
from app.routers.security import (
    AuthenticatedUser,
    get_current_user,
    require_authenticated_user,
    require_trusted_origin,
)


class FakeListUnitTypes:
    def __init__(self, result: list[UnitTypeDTO] | None = None) -> None:
        self.result = result if result is not None else []

    async def execute(self) -> list[UnitTypeDTO]:
        return self.result


class FakeCreateUnitType:
    def __init__(
        self,
        result: UnitTypeDTO | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.last_input: CreateUnitTypeInput | None = None

    async def execute(
        self,
        input_data: CreateUnitTypeInput,
        *,
        actor_admin_id: object,
    ) -> UnitTypeDTO:
        self.last_input = input_data
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


class FakeUpdateUnitType:
    def __init__(
        self,
        result: UnitTypeDTO | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.last_input: UpdateUnitTypeInput | None = None
        self.last_unit_type_id: object = None

    async def execute(
        self,
        unit_type_id: object,
        input_data: UpdateUnitTypeInput,
        *,
        actor_admin_id: object,
    ) -> UnitTypeDTO:
        self.last_unit_type_id = unit_type_id
        self.last_input = input_data
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


@pytest.fixture
def mock_user() -> AuthenticatedUser:
    return AuthenticatedUser(user_id=str(uuid4()))


@pytest.fixture
def mock_tenant_context() -> TenantContext:
    return TenantContext(
        subdomain="cbe",
        schema_name="tenant_cbe",
        session=AsyncMock(),
    )


def test_list_unit_types_endpoint_success(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut1_id = uuid4()
    ut2_id = uuid4()
    fake_unit_types = [
        UnitTypeDTO(
            id=ut1_id,
            name="Headquarters",
            level=0,
            capabilities={"can_have_divisions": True},
        ),
        UnitTypeDTO(
            id=ut2_id,
            name="Division",
            level=1,
            capabilities={"can_have_branches": True},
        ),
    ]

    fake_use_case = FakeListUnitTypes(result=fake_unit_types)

    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_list_unit_types_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/org-unit-types",
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                },
            )

            assert response.status_code == 200
            data = response.json()
            assert len(data) == 2
            assert data[0]["id"] == str(ut1_id)
            assert data[0]["name"] == "Headquarters"
            assert data[0]["level"] == 0
            assert data[0]["capabilities"] == {"can_have_divisions": True}
            assert "capability" not in data[0]

            assert data[1]["id"] == str(ut2_id)
            assert data[1]["name"] == "Division"
            assert data[1]["level"] == 1
            assert data[1]["capabilities"] == {"can_have_branches": True}
            assert "capability" not in data[1]
    finally:
        app.dependency_overrides.clear()


def test_list_unit_types_requires_authentication(
    mock_tenant_context: TenantContext,
) -> None:
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context

    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/org-unit-types",
                headers={"X-Tenant-Subdomain": "cbe"},
            )
            assert response.status_code == 401
            assert response.json()["error"]["message"] == "Authentication required"
    finally:
        app.dependency_overrides.clear()


def test_list_unit_types_identity_alias_endpoint(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    fake_unit_types = [
        UnitTypeDTO(
            id=ut_id,
            name="Headquarters",
            level=0,
            capabilities={},
        )
    ]
    fake_use_case = FakeListUnitTypes(result=fake_unit_types)

    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_list_unit_types_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/identity/org-unit-types",
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                },
            )

            assert response.status_code == 200
            data = response.json()
            assert len(data) == 1
            assert data[0]["id"] == str(ut_id)
            assert data[0]["name"] == "Headquarters"
            assert "capability" not in data[0]
    finally:
        app.dependency_overrides.clear()


def test_list_unit_types_endpoint_empty(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    fake_use_case = FakeListUnitTypes(result=[])

    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_list_unit_types_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/org-unit-types",
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                },
            )

            assert response.status_code == 200
            assert response.json() == []
    finally:
        app.dependency_overrides.clear()


def test_create_unit_type_endpoint_success(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    mock_dto = UnitTypeDTO(
        id=ut_id,
        name="Division",
        level=1,
        capabilities={"can_have_branches": True},
    )
    fake_use_case = FakeCreateUnitType(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/org-unit-types",
                json={
                    "name": "Division",
                    "level": 1,
                    "capabilities": {"can_have_branches": True},
                },
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )

            assert response.status_code == 201
            data = response.json()
            assert data["id"] == str(ut_id)
            assert data["name"] == "Division"
            assert data["level"] == 1
            assert data["capabilities"] == {"can_have_branches": True}
            assert "capability" not in data

            assert fake_use_case.last_input is not None
            assert fake_use_case.last_input.name == "Division"
            assert fake_use_case.last_input.level == 1
    finally:
        app.dependency_overrides.clear()


def test_create_unit_type_requires_authentication(
    mock_tenant_context: TenantContext,
) -> None:
    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/org-unit-types",
                json={"name": "Division", "level": 1},
                headers={
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 401
            assert response.json()["error"]["message"] == "Authentication required"
    finally:
        app.dependency_overrides.clear()


def test_create_unit_type_duplicate_conflict(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    fake_use_case = FakeCreateUnitType(
        error=UnitTypeAlreadyExistsError("Unit type 'Division' already exists")
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/org-unit-types",
                json={"name": "Division", "level": 1},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "unit_type_already_exists"
    finally:
        app.dependency_overrides.clear()


def test_create_unit_type_identity_alias(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    mock_dto = UnitTypeDTO(
        id=ut_id,
        name="Department",
        level=2,
        capabilities={},
    )
    fake_use_case = FakeCreateUnitType(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_create_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/identity/org-unit-types",
                json={"name": "Department", "level": 2},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 201
            assert response.json()["name"] == "Department"
    finally:
        app.dependency_overrides.clear()


def test_update_unit_type_endpoint_success(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    mock_dto = UnitTypeDTO(
        id=ut_id,
        name="Updated Division",
        level=1,
        capabilities={"can_have_branches": True},
    )
    fake_use_case = FakeUpdateUnitType(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_update_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/org-unit-types/{ut_id}",
                json={"name": "Updated Division"},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == str(ut_id)
            assert data["name"] == "Updated Division"
            assert data["level"] == 1
            assert data["capabilities"] == {"can_have_branches": True}
            assert fake_use_case.last_input is not None
            assert fake_use_case.last_input.name == "Updated Division"
            assert fake_use_case.last_input.level is None
    finally:
        app.dependency_overrides.clear()


def test_update_unit_type_endpoint_not_found(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    fake_use_case = FakeUpdateUnitType(
        error=UnitTypeNotFoundError(f"Unit type with id '{ut_id}' does not exist")
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_update_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/org-unit-types/{ut_id}",
                json={"name": "Nonexistent"},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "unit_type_not_found"
    finally:
        app.dependency_overrides.clear()


def test_update_unit_type_endpoint_duplicate_name(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    fake_use_case = FakeUpdateUnitType(
        error=UnitTypeAlreadyExistsError(
            "A unit type with name 'Division' already exists"
        )
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_update_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/org-unit-types/{ut_id}",
                json={"name": "Division"},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "unit_type_already_exists"
    finally:
        app.dependency_overrides.clear()


def test_update_unit_type_endpoint_put_and_aliases(
    mock_user: AuthenticatedUser,
    mock_tenant_context: TenantContext,
) -> None:
    ut_id = uuid4()
    mock_dto = UnitTypeDTO(
        id=ut_id,
        name="Branch",
        level=2,
        capabilities={},
    )
    fake_use_case = FakeUpdateUnitType(result=mock_dto)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: mock_user
    app.dependency_overrides[get_current_user] = lambda: CurrentUserContext(
        user_id=UUID(mock_user.user_id),
        email="admin@cbe.et",
        name="Admin User",
        role_name="admin",
        organisation_unit_id=None,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_tenant_context
    app.dependency_overrides[get_update_unit_type_use_case] = lambda: fake_use_case

    try:
        with TestClient(app) as client:
            # PUT /org-unit-types/{id}
            res_put = client.put(
                f"/api/v1/org-unit-types/{ut_id}",
                json={"level": 2},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert res_put.status_code == 200

            # PATCH /organization-unit-types/{id}
            res_alias1 = client.patch(
                f"/api/v1/organization-unit-types/{ut_id}",
                json={"level": 2},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert res_alias1.status_code == 200

            # PATCH /identity/org-unit-types/{id}
            res_alias2 = client.patch(
                f"/api/v1/identity/org-unit-types/{ut_id}",
                json={"level": 2},
                headers={
                    "Authorization": "Bearer mock-token",
                    "X-Tenant-Subdomain": "cbe",
                    "Origin": "http://localhost:3000",
                },
            )
            assert res_alias2.status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_update_unit_type_endpoint_unauthenticated() -> None:
    ut_id = uuid4()
    app.dependency_overrides[require_trusted_origin] = lambda: None
    try:
        with TestClient(app) as client:
            response = client.patch(
                f"/api/v1/org-unit-types/{ut_id}",
                json={"name": "Division"},
                headers={"X-Tenant-Subdomain": "cbe"},
            )
            assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()
