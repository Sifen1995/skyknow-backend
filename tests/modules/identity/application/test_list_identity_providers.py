from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.identity.application.identity_providers import (
    ListIdentityProviders,
    ListPublicSSOProviders,
)
from app.modules.identity.domain.enums import IdPType
from app.modules.identity.domain.models import IdentityProvider


@pytest.mark.asyncio
async def test_list_identity_providers_masks_oidc_client_secret() -> None:
    now = datetime.now(UTC)
    standalone_idp = IdentityProvider(
        id=uuid4(),
        name="Local Authentication",
        type=IdPType.STANDALONE,
        settings={},
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    oidc_with_secret = IdentityProvider(
        id=uuid4(),
        name="Okta SSO",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://dev-123.okta.com/oauth2/default",
            "client_id": "okta-client-id",
            "client_secret_enc": "gAAAAABencrypted_secret_value",
            "scopes": "openid profile email groups",
            "groups_claim": "groups",
        },
        auto_login_enabled=True,
        enforce_sso=True,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    oidc_without_secret = IdentityProvider(
        id=uuid4(),
        name="Public OIDC",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://accounts.google.com",
            "client_id": "google-client-id",
        },
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
        created_at=now,
        updated_at=now,
    )

    mock_repo = AsyncMock()
    mock_repo.list_all.return_value = [
        standalone_idp,
        oidc_with_secret,
        oidc_without_secret,
    ]

    use_case = ListIdentityProviders(idp_repo=mock_repo)
    results = await use_case.execute()

    assert len(results) == 3

    # Standalone
    assert results[0].name == "Local Authentication"
    assert results[0].type == "standalone"
    assert results[0].settings == {}

    # OIDC with encrypted secret masked
    assert results[1].name == "Okta SSO"
    assert results[1].type == "oidc"
    assert results[1].settings == {
        "issuer_url": "https://dev-123.okta.com/oauth2/default",
        "client_id": "okta-client-id",
        "has_client_secret": True,
        "scopes": "openid profile email groups",
        "groups_claim": "groups",
    }
    assert "client_secret" not in results[1].settings
    assert "client_secret_enc" not in results[1].settings

    # OIDC without secret
    assert results[2].name == "Public OIDC"
    assert results[2].settings == {
        "issuer_url": "https://accounts.google.com",
        "client_id": "google-client-id",
        "has_client_secret": False,
        "scopes": "openid profile email",
        "groups_claim": "groups",
    }
    mock_repo.list_all.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_public_sso_providers_returns_only_public_fields() -> None:
    now = datetime.now(UTC)
    active_idp = IdentityProvider(
        id=uuid4(),
        name="Okta SSO",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://dev-123.okta.com",
            "client_id": "okta-client",
            "client_secret_encrypted": "gAAAAABsecret",
        },
        auto_login_enabled=True,
        enforce_sso=True,
        is_active=True,
        created_at=now,
        updated_at=now,
    )

    mock_repo = AsyncMock()
    mock_repo.list_active.return_value = [active_idp]

    use_case = ListPublicSSOProviders(idp_repo=mock_repo)
    results = await use_case.execute()

    assert len(results) == 1
    assert results[0].id == active_idp.id
    assert results[0].name == "Okta SSO"
    assert results[0].type == "oidc"
    assert results[0].auto_login_enabled is True
    assert results[0].enforce_sso is True
    assert not hasattr(results[0], "settings")
    mock_repo.list_active.assert_awaited_once()
