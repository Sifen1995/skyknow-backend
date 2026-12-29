from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.composition.audit import get_audit_repository
from app.composition.identity import get_current_user, get_tenant_context
from app.main import app
from app.modules.audit.application.dtos import AuditLogListResponse, AuditLogResponse
from app.modules.audit.application.service import escape_csv_cell, scrub_secrets
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import Permission


def _make_user(
    *, role_name: str, permissions: list[str], org_unit_id: UUID | None = None
) -> CurrentUserContext:
    return CurrentUserContext(
        user_id=uuid4(),
        email=f"{role_name}@example.com",
        name=role_name.title(),
        role_name=role_name,
        organisation_unit_id=org_unit_id or uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset(permissions),
    )


def test_scrub_secrets_redacts_nested_sensitive_keys() -> None:
    payload = {
        "old_role_id": "abc",
        "password": "secret-password",
        "nested": {
            "client_secret": "xyz",
            "api_key": "k123",
            "safe": "ok",
            "items": [{"access_token": "tok", "label": "x"}],
        },
        "Authorization": "Bearer abc",
        "cookie": "sid=123",
    }
    cleaned = scrub_secrets(payload)
    assert cleaned["old_role_id"] == "abc"
    assert cleaned["password"] == "[REDACTED]"
    assert cleaned["nested"]["client_secret"] == "[REDACTED]"
    assert cleaned["nested"]["api_key"] == "[REDACTED]"
    assert cleaned["nested"]["safe"] == "ok"
    assert cleaned["nested"]["items"][0]["access_token"] == "[REDACTED]"
    assert cleaned["nested"]["items"][0]["label"] == "x"
    assert cleaned["Authorization"] == "[REDACTED]"
    assert cleaned["cookie"] == "[REDACTED]"


def test_escape_csv_cell_prevents_formula_injection() -> None:
    assert escape_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert escape_csv_cell("+1+1") == "'+1+1"
    assert escape_csv_cell("-2+3") == "'-2+3"
    assert escape_csv_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert escape_csv_cell("\tbad") == "'\tbad"
    assert escape_csv_cell("\rbad") == "'\rbad"
    assert escape_csv_cell("normal text") == "normal text"
    assert escape_csv_cell(None) == ""


@pytest.mark.asyncio
async def test_audit_endpoints_rbac_export_and_route_order() -> None:
    log_id = uuid4()
    sample = AuditLogResponse(
        id=log_id,
        created_at=datetime.now(UTC),
        actor_id=uuid4(),
        actor_email="admin@cbe.com",
        actor_role="admin",
        action="article.published",
        resource_type="article",
        resource_id=uuid4(),
        organisation_unit_id=uuid4(),
        organisation_unit_name="Digital Banking",
        status="success",
        ip_address="127.0.0.1",
        request_id="req-123",
        details={"note": "=SUM(1,2)"},
    )
    mock_repo = AsyncMock()
    mock_repo.list_logs.return_value = AuditLogListResponse(
        items=[sample], total=1, page=1, page_size=25
    )
    mock_repo.fetch_export_logs.return_value = ([sample], False)
    mock_repo.get_log.side_effect = PermissionError("Out of scope.")

    mock_ctx = SimpleNamespace(
        schema_name="tenant_cbe", subdomain="cbe", session=AsyncMock()
    )
    app.dependency_overrides[get_tenant_context] = lambda: mock_ctx
    app.dependency_overrides[get_audit_repository] = lambda: mock_repo

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Viewer blocked from reading audit logs
            viewer = _make_user(
                role_name="viewer", permissions=[Permission.ARTICLE_READ.value]
            )
            app.dependency_overrides[get_current_user] = lambda: viewer
            assert (await client.get("/api/v1/admin/audit-logs")).status_code == 403

            # 2. Admin can list audit logs
            admin = _make_user(
                role_name="admin", permissions=[Permission.AUDIT_READ.value]
            )
            app.dependency_overrides[get_current_user] = lambda: admin
            resp = await client.get(
                "/api/v1/admin/audit-logs?action=article.&page_size=25"
            )
            assert resp.status_code == 200
            assert resp.json()["total"] == 1
            assert resp.json()["items"][0]["action"] == "article.published"

            # 3. /export does not collide with /{log_id} and logs audit.exported
            with patch(
                "app.routers.audit.record_audit_event", new=AsyncMock()
            ) as mock_record:
                export_resp = await client.get(
                    "/api/v1/admin/audit-logs/export?format=csv"
                )
                assert export_resp.status_code == 200
                assert (
                    'attachment; filename="audit-logs-cbe-'
                    in export_resp.headers["content-disposition"]
                )
                assert export_resp.headers["x-export-truncated"] == "false"
                assert "article.published" in export_resp.text
                mock_record.assert_awaited_once()
                assert mock_record.await_args.kwargs["action"] == "audit.exported"

            # 4. Out-of-scope get_log returns 403
            detail_resp = await client.get(f"/api/v1/admin/audit-logs/{log_id}")
            assert detail_resp.status_code == 403

            # 5. Confirm no write methods are exposed on /api/v1/admin/audit-logs
            assert (
                await client.post("/api/v1/admin/audit-logs", json={})
            ).status_code == 405
            assert (
                await client.delete(f"/api/v1/admin/audit-logs/{log_id}")
            ).status_code == 405
    finally:
        app.dependency_overrides.clear()
