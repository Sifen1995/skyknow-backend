from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_current_user,
    get_tenant_context,
)
from app.main import app
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import Permission
from app.routers.security import require_trusted_origin


def _user(
    *, role_name: str, permissions: list[str], org_unit_id: UUID | None = None
) -> CurrentUserContext:
    return CurrentUserContext(
        user_id=uuid4(),
        email=f"{role_name}@cbe.et",
        name=role_name.title(),
        role_name=role_name,
        organisation_unit_id=org_unit_id or uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset(permissions),
    )


def _hydrated_user_row(
    *, user_id: UUID, role_id: UUID, org_id: UUID
) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        email="alice@cbe.et",
        name="Alice",
        status="active",
        onboarding_required=False,
        created_at=datetime.now(UTC),
        role_id=role_id,
        role_name="author",
        organisation_unit_id=org_id,
        organisation_unit_name="Digital Banking",
        organisation_unit_path="hq.digital_banking",
    )


def test_create_tenant_user_with_password_and_guards() -> None:
    role_id = uuid4()
    org_id = uuid4()
    idp_id = uuid4()
    mock_session = AsyncMock()
    admin = _user(
        role_name="admin", permissions=[p.value for p in Permission], org_unit_id=org_id
    )

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )

    try:
        client = TestClient(app)
        ok_ref = MagicMock()
        ok_ref.first.return_value = (1,)
        no_dup = MagicMock()
        no_dup.first.return_value = None
        idp_res = MagicMock()
        idp_res.scalar_one.return_value = idp_id
        hydrated = MagicMock()
        hydrated.one.return_value = _hydrated_user_row(
            user_id=uuid4(), role_id=role_id, org_id=org_id
        )

        # 1. Success with password -> 201 Created + audit event without password
        mock_session.execute.side_effect = [
            ok_ref,  # role exists
            ok_ref,  # org unit exists
            no_dup,  # no duplicate email
            MagicMock(),  # INSERT users
            MagicMock(),  # INSERT Local Authentication idp
            idp_res,  # SELECT idp id
            MagicMock(),  # INSERT user_identities
            hydrated,  # SELECT hydrated user
        ]
        with (
            patch("app.routers.admin_users.hash_password", return_value="hashed-pw"),
            patch(
                "app.routers.admin_users.record_audit_event", new=AsyncMock()
            ) as mock_audit,
        ):
            resp = client.post(
                "/api/v1/admin/users",
                json={
                    "name": "  Alice  ",
                    "email": "  Alice@CBE.et  ",
                    "organisation_unit_id": str(org_id),
                    "role_id": str(role_id),
                    "password": "StrongPassword123!",
                },
            )
            assert resp.status_code == 201
            assert resp.json()["email"] == "alice@cbe.et"
            assert resp.json()["role_name"] == "author"
            audit_kwargs = mock_audit.await_args.kwargs
            assert audit_kwargs["action"] == "user.created"
            assert audit_kwargs["details"]["auth_method"] == "password"
            assert "password" not in audit_kwargs["details"]

        # 2. Missing password with no active SSO IdP -> 422
        no_sso = MagicMock()
        no_sso.first.return_value = None
        mock_session.execute.side_effect = [ok_ref, ok_ref, no_sso]
        resp_422 = client.post(
            "/api/v1/admin/users",
            json={
                "name": "Bob",
                "email": "bob@cbe.et",
                "organisation_unit_id": str(org_id),
                "role_id": str(role_id),
            },
        )
        assert resp_422.status_code == 422

        # 3. Missing password with active SSO IdP -> 201 Created (sso_only)
        has_sso = MagicMock()
        has_sso.first.return_value = (1,)
        mock_session.execute.side_effect = [
            ok_ref,
            ok_ref,
            has_sso,
            no_dup,
            MagicMock(),  # INSERT users
            hydrated,
        ]
        with patch(
            "app.routers.admin_users.record_audit_event", new=AsyncMock()
        ) as mock_audit:
            resp_sso = client.post(
                "/api/v1/admin/users",
                json={
                    "name": "Alice",
                    "email": "alice@cbe.et",
                    "organisation_unit_id": str(org_id),
                    "role_id": str(role_id),
                },
            )
            assert resp_sso.status_code == 201
            assert mock_audit.await_args.kwargs["details"]["auth_method"] == "sso_only"

        # 4. Duplicate email -> 409 Conflict
        has_dup = MagicMock()
        has_dup.first.return_value = (1,)
        mock_session.execute.side_effect = [ok_ref, ok_ref, has_sso, has_dup]
        resp_409 = client.post(
            "/api/v1/admin/users",
            json={
                "name": "Alice",
                "email": "alice@cbe.et",
                "organisation_unit_id": str(org_id),
                "role_id": str(role_id),
            },
        )
        assert resp_409.status_code == 409

        # 5. Viewer without user:manage -> 403 Forbidden
        viewer = _user(role_name="viewer", permissions=[Permission.ARTICLE_READ.value])
        app.dependency_overrides[get_current_user] = lambda: viewer
        resp_403 = client.post(
            "/api/v1/admin/users",
            json={
                "name": "Eve",
                "email": "eve@cbe.et",
                "organisation_unit_id": str(org_id),
                "role_id": str(role_id),
                "password": "StrongPassword123!",
            },
        )
        assert resp_403.status_code == 403
    finally:
        app.dependency_overrides.clear()
