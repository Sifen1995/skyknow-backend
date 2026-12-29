from typing import Annotated, Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_assign_role_permissions_use_case,
    get_complete_onboarding_use_case,
    get_list_organisation_units_use_case,
    get_list_permissions_use_case,
    get_list_roles_use_case,
    get_replace_role_permissions_use_case,
    get_revoke_role_permission_use_case,
    get_role_use_case,
    get_tenant_context,
)
from app.core.rbac import assert_org_unit_access, build_require_permission
from app.main import app
from app.modules.identity.application.auth import GetCurrentUser
from app.modules.identity.application.dtos import (
    CurrentUserContext,
    PermissionCatalogDTO,
    RoleWithPermissionsDTO,
    TenantLoginResult,
    TenantUserProfile,
)
from app.modules.identity.application.errors import (
    InvalidPermissionCodeError,
    SystemAdminRoleProtectedError,
)
from app.modules.identity.application.roles import (
    AssignRolePermissions,
    ReplaceRolePermissions,
    RevokeRolePermission,
)
from app.modules.identity.domain.enums import UserStatus
from app.modules.identity.domain.models import Role, User
from app.modules.identity.domain.repository import (
    RolePermissionRepository,
    RoleWithPermissionsRecord,
)
from app.modules.identity.infrastructure.scope_service import (
    check_unit_type_capability,
    get_accessible_org_unit_ids,
)
from app.modules.identity.permissions import ROLE_PERMISSIONS, Permission
from app.routers.security import (
    AuthenticatedUser,
    get_current_user,
    require_authenticated_user,
    require_trusted_origin,
)


@pytest.mark.asyncio
async def test_get_current_user_loads_fresh_role_and_onboarding_state() -> None:
    user_id = uuid4()
    role_id = uuid4()
    org_unit_id = uuid4()
    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id.return_value = User(
        id=user_id,
        role_id=role_id,
        organisation_unit_id=org_unit_id,
        name="Author User",
        email="author@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=False,
        role=Role(id=role_id, name="author", scope="own_unit"),  # type: ignore[arg-type]
    )
    mock_role_repo = AsyncMock()
    mock_role_repo.get_permissions_for_role.return_value = {
        "article:read",
        "article:create",
        "article:edit",
    }

    use_case = GetCurrentUser(
        user_repository=mock_user_repo, role_repository=mock_role_repo
    )
    ctx = await use_case.execute(user_id=user_id, subdomain="cbe")
    assert ctx.user_id == user_id
    assert ctx.role_name == "author"
    assert ctx.organisation_unit_id == org_unit_id
    assert ctx.onboarding_required is False
    assert ctx.permissions == frozenset(
        {"article:read", "article:create", "article:edit"}
    )
    mock_role_repo.get_permissions_for_role.assert_awaited_once_with(role_id)


def test_onboarding_required_blocks_require_permission_but_allows_onboarding_routes() -> (
    None
):
    user_id = uuid4()
    org_unit_id = uuid4()
    onboarding_user = CurrentUserContext(
        user_id=user_id,
        email="new@cbe.et",
        name="New User",
        role_name="viewer",
        organisation_unit_id=None,
        onboarding_required=True,
        status="active",
    )

    fake_list_units = AsyncMock()
    fake_list_units.execute.return_value = []
    fake_complete_onboarding = AsyncMock()
    fake_complete_onboarding.execute.return_value = TenantLoginResult(
        user=TenantUserProfile(
            id=user_id,
            name="New User",
            email="new@cbe.et",
            role="viewer",
            organisation_unit_id=org_unit_id,
            status="active",
            is_admin=False,
        ),
        access_token="fresh-token",
        refresh_token="fresh-refresh",
        family_id=uuid4(),
        current_generation=1,
        expires_in=900,
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_user] = lambda: AuthenticatedUser(
        user_id=str(user_id)
    )
    app.dependency_overrides[get_current_user] = lambda: onboarding_user
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=AsyncMock()
    )
    app.dependency_overrides[get_list_organisation_units_use_case] = lambda: (
        fake_list_units
    )
    app.dependency_overrides[get_complete_onboarding_use_case] = lambda: (
        fake_complete_onboarding
    )

    try:
        client = TestClient(app)
        # Blocked by require_permission while onboarding_required=True
        blocked_resp = client.post(
            "/api/v1/org-units",
            json={"name": "Finance", "unit_type_id": str(uuid4())},
        )
        assert blocked_resp.status_code == 403
        assert "onboarding" in blocked_resp.json()["error"]["message"].lower()

        # Allowed during onboarding
        units_resp = client.get("/api/v1/org-units")
        assert units_resp.status_code == 200

        onboard_resp = client.post(
            "/api/v1/auth/onboarding",
            json={"organisation_unit_id": str(org_unit_id)},
        )
        assert onboard_resp.status_code == 200
        assert onboard_resp.json()["onboarding_required"] is False
    finally:
        app.dependency_overrides.clear()


def test_viewer_gets_403_on_article_create_and_org_unit_manage() -> None:
    viewer_user = CurrentUserContext(
        user_id=uuid4(),
        email="viewer@cbe.et",
        name="Viewer",
        role_name="viewer",
        organisation_unit_id=uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset({Permission.ARTICLE_READ.value}),
    )

    test_app = FastAPI()

    def _current_user() -> CurrentUserContext:
        return viewer_user

    require_perm = build_require_permission(_current_user)

    @test_app.post("/articles")
    def create_article(
        _user: Annotated[
            CurrentUserContext, Depends(require_perm(Permission.ARTICLE_CREATE))
        ],
    ) -> dict[str, bool]:
        return {"ok": True}

    @test_app.post("/org-units")
    def create_org_unit(
        _user: Annotated[
            CurrentUserContext, Depends(require_perm(Permission.ORG_UNIT_MANAGE))
        ],
    ) -> dict[str, bool]:
        return {"ok": True}

    @test_app.get("/articles")
    def read_article(
        _user: Annotated[
            CurrentUserContext, Depends(require_perm(Permission.ARTICLE_READ))
        ],
    ) -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(test_app)
    assert client.get("/articles").status_code == 200
    assert client.post("/articles").status_code == 403
    assert client.post("/org-units").status_code == 403


@pytest.mark.asyncio
async def test_author_tree_scope_and_capability_ceiling() -> None:
    division_id = uuid4()
    child_dept_id = uuid4()
    sibling_division_id = uuid4()

    # Mock CTE result returning Division + its Child Department
    mock_db = AsyncMock()
    cte_result = MagicMock()
    cte_result.all.return_value = [(division_id,), (child_dept_id,)]
    cap_enabled = MagicMock()
    cap_enabled.scalar_one_or_none.return_value = {"can_author": True}
    cap_disabled = MagicMock()
    cap_disabled.scalar_one_or_none.return_value = {"can_author": False}
    mock_db.execute.side_effect = [
        cte_result,
        cap_enabled,
        cte_result,
        cte_result,
        cap_disabled,
    ]

    class _ScopeAdapter:
        async def get_accessible_org_unit_ids(
            self, role_name: str, user_org_unit_id: object
        ) -> set[object] | None:
            return await get_accessible_org_unit_ids(
                mock_db,
                role_name,
                user_org_unit_id,  # type: ignore[arg-type]
            )

        async def check_unit_type_capability(
            self, target_org_unit_id: object, required_capability: str
        ) -> bool:
            return await check_unit_type_capability(
                mock_db,
                target_org_unit_id,
                required_capability,  # type: ignore[arg-type]
            )

    author_user = CurrentUserContext(
        user_id=uuid4(),
        email="author@cbe.et",
        name="Author",
        role_name="author",
        organisation_unit_id=division_id,
        onboarding_required=False,
        status="active",
    )
    checker = _ScopeAdapter()

    # Passes for child Department with capability enabled
    await assert_org_unit_access(
        checker, author_user, child_dept_id, required_capability="can_author"
    )

    # 403 for sibling Division outside subtree
    with pytest.raises(HTTPException) as exc_info:
        await assert_org_unit_access(checker, author_user, sibling_division_id)
    assert exc_info.value.status_code == 403

    # 403 when unit_type lacks required_capability
    with pytest.raises(HTTPException) as cap_exc:
        await assert_org_unit_access(
            checker, author_user, child_dept_id, required_capability="can_author"
        )
    assert cap_exc.value.status_code == 403


@pytest.mark.asyncio
async def test_admin_has_tenant_wide_scope_and_all_permissions() -> None:
    mock_db = AsyncMock()
    assert await get_accessible_org_unit_ids(mock_db, "admin", uuid4()) is None
    mock_db.execute.assert_not_called()
    assert ROLE_PERMISSIONS["admin"] == set(Permission)


@pytest.mark.asyncio
async def test_dynamic_role_permissions_assign_revoke_and_admin_guardrail() -> None:
    reviewer_role_id = uuid4()
    admin_role_id = uuid4()
    store: dict[UUID, set[str]] = {
        reviewer_role_id: {"article:read", "article:review"},
        admin_role_id: {p.value for p in Permission},
    }

    class InMemoryRolePermissionRepo(RolePermissionRepository):
        async def list_public_permissions(self) -> list[Any]:
            return []

        async def get_existing_permission_codes(self, codes: list[str]) -> set[str]:
            valid = {p.value for p in Permission}
            return {c for c in codes if c in valid}

        async def list_roles_with_permissions(self) -> list[RoleWithPermissionsRecord]:
            return []

        async def get_role_with_permissions(
            self, role_id: UUID
        ) -> RoleWithPermissionsRecord | None:
            if role_id == reviewer_role_id:
                return RoleWithPermissionsRecord(
                    id=reviewer_role_id,
                    name="reviewer",
                    scope="unit_and_below",
                    description="Content Reviewer",
                    is_system=True,
                    permissions=sorted(store[reviewer_role_id]),
                )
            if role_id == admin_role_id:
                return RoleWithPermissionsRecord(
                    id=admin_role_id,
                    name="admin",
                    scope="company",
                    description="Full Platform Administrator",
                    is_system=True,
                    permissions=sorted(store[admin_role_id]),
                )
            return None

        async def assign_permissions(self, role_id: UUID, codes: list[str]) -> None:
            store[role_id].update(codes)

        async def revoke_permission(self, role_id: UUID, permission_code: str) -> None:
            store[role_id].discard(permission_code)

        async def replace_permissions(self, role_id: UUID, codes: list[str]) -> None:
            store[role_id] = set(codes)

    repo = InMemoryRolePermissionRepo()
    assign_uc = AssignRolePermissions(repo)
    revoke_uc = RevokeRolePermission(repo)
    replace_uc = ReplaceRolePermissions(repo)

    # 1. Assign article:publish to reviewer -> immediately effective in require_permission
    updated = await assign_uc.execute(reviewer_role_id, ["article:publish"])
    assert "article:publish" in updated.permissions

    test_app = FastAPI()

    def _reviewer_ctx() -> CurrentUserContext:
        return CurrentUserContext(
            user_id=uuid4(),
            email="reviewer@cbe.et",
            name="Reviewer",
            role_name="reviewer",
            organisation_unit_id=uuid4(),
            onboarding_required=False,
            status="active",
            permissions=frozenset(store[reviewer_role_id]),
        )

    require_perm = build_require_permission(_reviewer_ctx)

    @test_app.post("/publish")
    def publish(
        _user: Annotated[
            CurrentUserContext, Depends(require_perm(Permission.ARTICLE_PUBLISH))
        ],
    ) -> dict[str, bool]:
        return {"published": True}

    client = TestClient(test_app)
    assert client.post("/publish").status_code == 200

    # 2. Revoke article:publish -> immediately returns 403 without re-login
    revoked = await revoke_uc.execute(reviewer_role_id, "article:publish")
    assert "article:publish" not in revoked.permissions
    assert client.post("/publish").status_code == 403

    # 3. Unknown permission code -> 400 InvalidPermissionCodeError
    with pytest.raises(InvalidPermissionCodeError):
        await assign_uc.execute(reviewer_role_id, ["nonexistent:perm"])

    # 4. System admin lockout guardrail -> 403 SystemAdminRoleProtectedError
    with pytest.raises(SystemAdminRoleProtectedError):
        await revoke_uc.execute(admin_role_id, "role:manage")
    with pytest.raises(SystemAdminRoleProtectedError):
        await replace_uc.execute(admin_role_id, ["article:read"])


def test_role_permissions_admin_endpoints() -> None:
    role_id = uuid4()
    admin_user = CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin",
        role_name="admin",
        organisation_unit_id=uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )
    role_dto = RoleWithPermissionsDTO(
        id=role_id,
        name="reviewer",
        scope="unit_and_below",
        description="Content Reviewer",
        is_system=True,
        permissions=["article:publish", "article:read", "article:review"],
    )

    fake_list_perms = AsyncMock()
    fake_list_perms.execute.return_value = [
        PermissionCatalogDTO(
            code="article:read", module="knowledge_base", description="Read"
        )
    ]
    fake_list_roles = AsyncMock()
    fake_list_roles.execute.return_value = [role_dto]
    fake_get_role = AsyncMock()
    fake_get_role.execute.return_value = role_dto
    fake_assign = AsyncMock()
    fake_assign.execute.return_value = role_dto
    fake_revoke = AsyncMock()
    fake_revoke.execute.return_value = RoleWithPermissionsDTO(
        id=role_id,
        name="reviewer",
        scope="unit_and_below",
        description="Content Reviewer",
        is_system=True,
        permissions=["article:read", "article:review"],
    )
    fake_replace = AsyncMock()
    fake_replace.execute.return_value = role_dto

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=AsyncMock()
    )
    app.dependency_overrides[get_list_permissions_use_case] = lambda: fake_list_perms
    app.dependency_overrides[get_list_roles_use_case] = lambda: fake_list_roles
    app.dependency_overrides[get_role_use_case] = lambda: fake_get_role
    app.dependency_overrides[get_assign_role_permissions_use_case] = lambda: fake_assign
    app.dependency_overrides[get_revoke_role_permission_use_case] = lambda: fake_revoke
    app.dependency_overrides[get_replace_role_permissions_use_case] = lambda: (
        fake_replace
    )

    try:
        client = TestClient(app)
        assert client.get("/api/v1/permissions").status_code == 200
        assert client.get("/api/v1/roles").status_code == 200
        assert client.get(f"/api/v1/roles/{role_id}").status_code == 200
        post_resp = client.post(
            f"/api/v1/roles/{role_id}/permissions",
            json={"permission_codes": ["article:publish"]},
        )
        assert post_resp.status_code == 200
        assert "article:publish" in post_resp.json()["permissions"]

        del_resp = client.delete(f"/api/v1/roles/{role_id}/permissions/article:publish")
        assert del_resp.status_code == 200
        assert "article:publish" not in del_resp.json()["permissions"]

        put_resp = client.put(
            f"/api/v1/roles/{role_id}/permissions",
            json={"permission_codes": ["article:read", "article:publish"]},
        )
        assert put_resp.status_code == 200
    finally:
        app.dependency_overrides.clear()
