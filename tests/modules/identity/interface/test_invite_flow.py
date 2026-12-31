import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.composition.database import get_db
from app.composition.identity import TenantContext, get_tenant_context
from app.composition.redis import get_arq_redis
from app.core.email import send_email
from app.main import app
from app.modules.identity.application.auth import TenantLogin
from app.modules.identity.application.dtos import TenantLoginRequest
from app.modules.identity.application.errors import TenantAuthenticationFailedError
from app.modules.identity.domain.enums import UserStatus
from app.routers.security import (
    require_authenticated_platform_admin,
    require_trusted_origin,
)


@pytest.mark.asyncio
async def test_console_email_sender_logs_invite_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("INFO", logger="app.core.email"):
        await send_email(
            to_email="admin@cbe.et",
            to_name="CBE Admin",
            subject="You're invited",
            html_body="<p>hi</p>",
            text_body="http://localhost:7000/accept-invite?tenant=cbe#token=abc123",
            provider="console",
        )
    assert "admin@cbe.et" in caplog.text
    assert "#token=abc123" in caplog.text


@pytest.mark.asyncio
async def test_login_returns_401_for_pending_invited_user() -> None:
    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_email.return_value = SimpleNamespace(
        id=uuid4(),
        email="pending@cbe.et",
        status=UserStatus.PENDING,
    )
    use_case = TenantLogin(
        user_repository=mock_user_repo,
        identity_repository=AsyncMock(),
        refresh_token_repository=AsyncMock(),
        access_token_ttl_seconds=900,
        refresh_token_ttl_seconds=3600,
        jwt_secret_key="test-secret-key-with-enough-length",
        jwt_algorithm="HS256",
    )
    with pytest.raises(TenantAuthenticationFailedError):
        await use_case.execute(
            TenantLoginRequest(email="pending@cbe.et", password="SomePassword123!"),
            subdomain="cbe",
        )


def test_validate_accept_and_resend_invite_endpoints() -> None:
    mock_session = AsyncMock()
    mock_arq = AsyncMock()
    user_id = uuid4()
    invite_id = uuid4()
    org_id = uuid4()
    expires_at = datetime.now(UTC) + timedelta(hours=48)
    raw_token = "raw-invite-token-123456"
    expected_hash = hashlib.sha256(raw_token.encode()).hexdigest()

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_authenticated_platform_admin] = lambda: (
        SimpleNamespace(admin_id=str(uuid4()))
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )
    app.dependency_overrides[get_db] = lambda: mock_session
    app.dependency_overrides[get_arq_redis] = lambda: mock_arq

    try:
        client = TestClient(app)

        # 1. validate-invite: valid token -> 200
        valid_row = MagicMock()
        valid_row.first.return_value = SimpleNamespace(
            expires_at=expires_at,
            email="admin@cbe.et",
            name="CBE Admin",
        )
        mock_session.execute.side_effect = [valid_row]
        resp = client.post("/api/v1/auth/validate-invite", json={"token": raw_token})
        assert resp.status_code == 200
        assert resp.json()["valid"] is True
        assert resp.json()["email"] == "admin@cbe.et"
        assert (
            mock_session.execute.call_args_list[0].args[1]["token_hash"]
            == expected_hash
        )

        # 2. validate-invite: invalid/used/revoked token -> 400
        missing_row = MagicMock()
        missing_row.first.return_value = None
        mock_session.execute.side_effect = [missing_row]
        bad_resp = client.post("/api/v1/auth/validate-invite", json={"token": "bad"})
        assert bad_resp.status_code == 400

        # 3. accept-invite: short password -> 422
        short_pw = client.post(
            "/api/v1/auth/accept-invite",
            json={"token": raw_token, "password": "short"},
        )
        assert short_pw.status_code == 422

        # 4. accept-invite: valid token + strong password -> 200 & audit logged
        accept_row = MagicMock()
        accept_row.first.return_value = SimpleNamespace(
            invite_id=invite_id,
            user_id=user_id,
            email="admin@cbe.et",
            organisation_unit_id=org_id,
        )
        idp_res = MagicMock()
        idp_res.scalar_one.return_value = uuid4()
        mock_session.execute.side_effect = [
            accept_row,  # lookup invite
            MagicMock(),  # ensure Local Authentication IdP
            idp_res,  # SELECT idp id
            MagicMock(),  # upsert user_identities
            MagicMock(),  # UPDATE users -> active
            MagicMock(),  # UPDATE user_invitations -> used_at
        ]
        with (
            patch("app.routers.identity.hash_password", return_value="hashed-pw"),
            patch(
                "app.routers.identity.record_audit_event", new=AsyncMock()
            ) as mock_audit,
        ):
            acc_resp = client.post(
                "/api/v1/auth/accept-invite",
                json={"token": raw_token, "password": "VeryStrongPassword123!"},
            )
            assert acc_resp.status_code == 200
            assert acc_resp.json()["activated"] is True
            assert mock_audit.await_args.kwargs["action"] == "user.invite_accepted"
            assert "password" not in (mock_audit.await_args.kwargs.get("details") or {})

        # 5. resend-invite: already activated -> 409
        tenant_row = MagicMock()
        tenant_row.first.return_value = SimpleNamespace(
            name="Commercial Bank", subdomain="cbe"
        )
        active_admin = MagicMock()
        active_admin.first.return_value = SimpleNamespace(
            id=user_id,
            name="CBE Admin",
            email="admin@cbe.et",
            status="active",
            has_password=True,
        )
        mock_session.execute.side_effect = [tenant_row, MagicMock(), active_admin]
        conflict_resp = client.post("/api/v1/platform-admin/tenants/cbe/resend-invite")
        assert conflict_resp.status_code == 409

        # 6. resend-invite: pending admin -> revokes old, creates new, enqueues email
        pending_admin = MagicMock()
        pending_admin.first.return_value = SimpleNamespace(
            id=user_id,
            name="CBE Admin",
            email="admin@cbe.et",
            status="pending",
            has_password=False,
        )
        mock_session.execute.side_effect = [
            tenant_row,
            MagicMock(),  # set_tenant_search_path
            pending_admin,
            MagicMock(),  # revoke old invites
            MagicMock(),  # insert new invite
        ]
        ok_resend = client.post("/api/v1/platform-admin/tenants/cbe/resend-invite")
        assert ok_resend.status_code == 200
        mock_arq.enqueue_job.assert_awaited_once()
        assert mock_arq.enqueue_job.await_args.args[0] == "send_invitation_email"
        assert "#token=" in mock_arq.enqueue_job.await_args.kwargs["invite_url"]
    finally:
        app.dependency_overrides.clear()
