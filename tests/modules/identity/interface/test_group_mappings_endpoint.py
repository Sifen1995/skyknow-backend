from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_current_user,
    get_tenant_context,
)
from app.main import app
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.infrastructure.identity_providers import (
    jit_provision_user,
    resolve_group_mapping,
)
from app.modules.identity.permissions import Permission
from app.routers.security import require_trusted_origin


@pytest.fixture(autouse=True)
def _mock_audit_events() -> object:
    with patch(
        "app.routers.admin_group_mappings.record_audit_event",
        new=AsyncMock(),
    ):
        yield


def _admin_user() -> CurrentUserContext:
    return CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin",
        role_name="admin",
        organisation_unit_id=uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )


def _mapping_row(
    *,
    mapping_id=None,
    idp_id=None,
    org_unit_id=None,
    role_id=None,
    external_group_key="Network-Ops",
):
    row = MagicMock()
    row.id = mapping_id or uuid4()
    row.identity_provider_id = idp_id or uuid4()
    row.provider_name = "Keycloak"
    row.external_group_key = external_group_key
    row.organisation_unit_id = org_unit_id or uuid4()
    row.organisation_unit_name = "Network Operations"
    row.organisation_unit_path = "root.network_operations"
    row.role_id = role_id or uuid4()
    row.role_name = "author"
    row.priority = 10
    row.created_at = datetime.now(UTC)
    return row


def test_group_mappings_crud_and_conflict_handling() -> None:
    mock_session = AsyncMock()
    admin = _admin_user()
    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )

    idp_id = uuid4()
    org_id = uuid4()
    role_id = uuid4()
    mapping_id = uuid4()
    row = _mapping_row(
        mapping_id=mapping_id, idp_id=idp_id, org_unit_id=org_id, role_id=role_id
    )

    try:
        client = TestClient(app)

        # 1. GET list
        list_res = MagicMock()
        list_res.all.return_value = [row]
        mock_session.execute.side_effect = [list_res]
        resp = client.get("/api/v1/admin/group-mappings?search=network")
        assert resp.status_code == 200
        assert len(resp.json()) == 1
        assert resp.json()[0]["organisation_unit_name"] == "Network Operations"
        assert resp.json()[0]["role_name"] == "author"

        # 2. POST 201 Created
        ok_ref = MagicMock()
        ok_ref.first.return_value = (1,)
        no_dup = MagicMock()
        no_dup.first.return_value = None
        ins_res = MagicMock()
        ins_row = MagicMock()
        ins_row.id = mapping_id
        ins_res.first.return_value = ins_row
        hydrated_res = MagicMock()
        hydrated_res.first.return_value = row
        mock_session.execute.side_effect = [
            ok_ref,  # idp exists
            ok_ref,  # org unit exists
            ok_ref,  # role exists
            no_dup,  # no duplicate
            ins_res,  # insert
            hydrated_res,  # fetch hydrated
        ]
        create_resp = client.post(
            "/api/v1/admin/group-mappings",
            json={
                "identity_provider_id": str(idp_id),
                "external_group_key": "  Network-Ops  ",
                "organisation_unit_id": str(org_id),
                "role_id": str(role_id),
                "priority": 10,
            },
        )
        assert create_resp.status_code == 201
        assert create_resp.json()["external_group_key"] == "Network-Ops"
        assert create_resp.json()["provider_name"] == "Keycloak"

        # 3. POST 409 Conflict on duplicate
        dup_res = MagicMock()
        dup_res.first.return_value = (mapping_id,)
        mock_session.execute.side_effect = [ok_ref, ok_ref, ok_ref, dup_res]
        dup_resp = client.post(
            "/api/v1/admin/group-mappings",
            json={
                "identity_provider_id": str(idp_id),
                "external_group_key": "network-ops",
                "organisation_unit_id": str(org_id),
                "role_id": str(role_id),
            },
        )
        assert dup_resp.status_code == 409

        # 4. PATCH 200 OK
        existing_res = MagicMock()
        existing_res.first.return_value = row
        mock_session.execute.side_effect = [
            existing_res,
            ok_ref,  # updated org unit exists
            no_dup,  # no duplicate
            MagicMock(),  # update
            hydrated_res,  # fetch hydrated
        ]
        patch_resp = client.patch(
            f"/api/v1/admin/group-mappings/{mapping_id}",
            json={"organisation_unit_id": str(org_id), "priority": 5},
        )
        assert patch_resp.status_code == 200

        # 5. DELETE 204 No Content & 404 when missing
        del_ok = MagicMock()
        del_ok.first.return_value = SimpleNamespace(
            id=mapping_id,
            external_group_key="Network-Ops",
            organisation_unit_id=org_id,
            role_id=role_id,
        )
        del_missing = MagicMock()
        del_missing.first.return_value = None
        mock_session.execute.side_effect = [del_ok, del_missing]
        del_resp = client.delete(f"/api/v1/admin/group-mappings/{mapping_id}")
        assert del_resp.status_code == 204
        del_resp_404 = client.delete(f"/api/v1/admin/group-mappings/{mapping_id}")
        assert del_resp_404.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resolve_group_mapping_case_insensitive_and_jit_bypass() -> None:
    idp_id = uuid4()
    org_id = uuid4()
    role_id = uuid4()
    viewer_role_id = uuid4()

    mock_db = AsyncMock()
    matched_rows = MagicMock()
    matched_rows.all.return_value = [(org_id, role_id)]
    mock_db.execute.return_value = matched_rows

    resolved_org, resolved_role = await resolve_group_mapping(
        mock_db, idp_id, ["  NETWORK-OPS  "]
    )
    assert resolved_org == org_id
    assert resolved_role == role_id
    stmt_sql = str(mock_db.execute.call_args.args[0])
    assert "lower(" in stmt_sql.lower()

    # JIT brand-new user with matching group bypasses onboarding
    mock_jit_db = AsyncMock()
    mock_jit_db.add = MagicMock()
    returning_none = MagicMock()
    returning_none.scalar_one_or_none.return_value = None
    email_none = MagicMock()
    email_none.scalar_one_or_none.return_value = None
    group_match = MagicMock()
    group_match.all.return_value = [(org_id, role_id)]
    mock_jit_db.execute.side_effect = [returning_none, email_none, group_match]

    user = await jit_provision_user(
        mock_jit_db,
        SimpleNamespace(
            idp_id=idp_id,
            sub="oidc-sub-1",
            email="alice@cbe.et",
            name="Alice",
            groups=["network-ops"],
        ),
    )
    assert user.organisation_unit_id == org_id
    assert user.role_id == role_id
    assert user.onboarding_required is False

    # JIT brand-new user with zero matching groups falls back to viewer + onboarding_required=True
    mock_fallback_db = AsyncMock()
    mock_fallback_db.add = MagicMock()
    no_groups = MagicMock()
    no_groups.all.return_value = []
    viewer_res = MagicMock()
    viewer_res.scalar_one_or_none.return_value = viewer_role_id
    mock_fallback_db.execute.side_effect = [returning_none, email_none, viewer_res]

    fallback_user = await jit_provision_user(
        mock_fallback_db,
        SimpleNamespace(
            idp_id=idp_id,
            sub="oidc-sub-2",
            email="bob@cbe.et",
            name="Bob",
            groups=[],
        ),
    )
    assert fallback_user.organisation_unit_id is None
    assert fallback_user.role_id == viewer_role_id
    assert fallback_user.onboarding_required is True
