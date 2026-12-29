from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app.core.crypto import decrypt_secret, encrypt_secret
from app.modules.identity.application.dtos import (
    CreateIdentityProviderInput,
    OIDCSettingsInput,
    UpdateIdentityProviderInput,
)
from app.modules.identity.application.errors import (
    IdentityProviderAlreadyExistsError,
    IdentityProviderInUseError,
    IdentityProviderNotFoundError,
    InvalidIdentityProviderDataError,
    OIDCCallbackError,
    OIDCExchangeError,
    TenantUserDisabledError,
)
from app.modules.identity.application.identity_providers import (
    CreateIdentityProvider,
    DeleteIdentityProvider,
    ExchangeOIDCCode,
    HandleOIDCCallback,
    InitiateOIDCLogin,
    OIDCDiscoveryTester,
    UpdateIdentityProvider,
)
from app.modules.identity.domain.enums import IdPType, UserStatus
from app.modules.identity.domain.models import IdentityProvider, Role, User
from app.modules.identity.domain.repository import (
    OIDCDiscoveryFetchError,
    OIDCExchangeRecord,
    OIDCIdTokenVerificationError,
    OIDCStateRecord,
    RoleRecord,
)


@pytest.mark.asyncio
async def test_create_identity_provider_encrypts_client_secret() -> None:
    fernet_key = Fernet.generate_key()
    actor_id = uuid4()

    mock_repo = AsyncMock()
    mock_repo.get_by_name.return_value = None
    mock_repo.get_active_autologin.return_value = None

    async def fake_create(provider: IdentityProvider) -> IdentityProvider:
        now = datetime.now(UTC)
        provider.id = uuid4()
        provider.created_at = now
        provider.updated_at = now
        return provider

    mock_repo.create.side_effect = fake_create
    mock_audit_repo = AsyncMock()

    use_case = CreateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=mock_audit_repo,
        encryption_key=fernet_key,
    )

    dto = CreateIdentityProviderInput(
        name="  Okta Prod  ",
        type="oidc",
        settings=OIDCSettingsInput(
            issuer_url="https://company.okta.com/oauth2/default",
            client_id="my-client-id",
            client_secret="super-secret-value",
            scopes="openid profile email groups",
            groups_claim="groups",
        ),
        auto_login_enabled=True,
        is_active=True,
        enforce_sso=True,
    )

    result = await use_case.execute(dto, actor_admin_id=actor_id)

    # Verify DB persistence encrypted the secret into settings["client_secret_encrypted"]
    created_model = mock_repo.create.call_args[0][0]
    assert created_model.name == "Okta Prod"
    assert "client_secret" not in created_model.settings
    assert "client_secret_encrypted" in created_model.settings
    encrypted = created_model.settings["client_secret_encrypted"]
    assert encrypted != "super-secret-value"
    assert decrypt_secret(encrypted, key=fernet_key) == "super-secret-value"

    # Verify masked response
    assert result.name == "Okta Prod"
    assert result.type == "oidc"
    assert result.settings == {
        "issuer_url": "https://company.okta.com/oauth2/default",
        "client_id": "my-client-id",
        "has_client_secret": True,
        "scopes": "openid profile email groups",
        "groups_claim": "groups",
    }
    assert result.auto_login_enabled is True
    assert result.enforce_sso is True
    mock_audit_repo.log.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_identity_provider_without_client_secret() -> None:
    fernet_key = Fernet.generate_key()
    mock_repo = AsyncMock()
    mock_repo.get_by_name.return_value = None

    async def fake_create(provider: IdentityProvider) -> IdentityProvider:
        now = datetime.now(UTC)
        provider.id = uuid4()
        provider.created_at = now
        provider.updated_at = now
        return provider

    mock_repo.create.side_effect = fake_create
    mock_audit_repo = AsyncMock()

    use_case = CreateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=mock_audit_repo,
        encryption_key=fernet_key,
    )

    dto = CreateIdentityProviderInput(
        name="Public OIDC",
        type="oidc",
        settings=OIDCSettingsInput(
            issuer_url="https://accounts.google.com",
            client_id="public-client",
            client_secret=None,
        ),
    )

    result = await use_case.execute(dto, actor_admin_id=uuid4())
    created_model = mock_repo.create.call_args[0][0]
    assert "client_secret_encrypted" not in created_model.settings
    assert result.settings["has_client_secret"] is False
    mock_repo.disable_all_autologin.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_identity_provider_duplicate_name_raises() -> None:
    mock_repo = AsyncMock()
    mock_repo.get_by_name.return_value = IdentityProvider(
        id=uuid4(),
        name="Okta",
        type=IdPType.OIDC,
        settings={},
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
    )
    use_case = CreateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=AsyncMock(),
        encryption_key=Fernet.generate_key(),
    )

    dto = CreateIdentityProviderInput(
        name="Okta",
        type="oidc",
        settings=OIDCSettingsInput(
            issuer_url="https://company.okta.com",
            client_id="cid",
        ),
    )
    with pytest.raises(IdentityProviderAlreadyExistsError):
        await use_case.execute(dto, actor_admin_id=uuid4())


@pytest.mark.asyncio
async def test_create_identity_provider_disables_existing_autologin_first() -> None:
    call_order: list[str] = []
    mock_repo = AsyncMock()
    mock_repo.get_by_name.return_value = None

    async def fake_disable() -> None:
        call_order.append("disable_all_autologin")

    async def fake_create(provider: IdentityProvider) -> IdentityProvider:
        call_order.append("create")
        now = datetime.now(UTC)
        provider.id = uuid4()
        provider.created_at = now
        provider.updated_at = now
        return provider

    mock_repo.disable_all_autologin.side_effect = fake_disable
    mock_repo.create.side_effect = fake_create

    use_case = CreateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=AsyncMock(),
        encryption_key=Fernet.generate_key(),
    )

    dto = CreateIdentityProviderInput(
        name="New SSO",
        type="oidc",
        settings=OIDCSettingsInput(
            issuer_url="https://company.okta.com",
            client_id="cid",
        ),
        auto_login_enabled=True,
        is_active=True,
    )
    result = await use_case.execute(dto, actor_admin_id=uuid4())

    assert result.auto_login_enabled is True
    assert call_order == ["disable_all_autologin", "create"]
    mock_repo.disable_all_autologin.assert_awaited_once()


@pytest.mark.asyncio
async def test_oidc_discovery_success() -> None:
    mock_client = AsyncMock()
    mock_client.fetch_configuration.return_value = {
        "issuer": "https://sso.example.com",
        "authorization_endpoint": "https://sso.example.com/auth",
        "token_endpoint": "https://sso.example.com/token",
        "jwks_uri": "https://sso.example.com/certs",
    }
    service = OIDCDiscoveryTester(discovery_client=mock_client)
    res = await service.test_oidc_discovery("https://sso.example.com")

    assert res.valid is True
    assert res.issuer == "https://sso.example.com"
    assert res.authorization_endpoint == "https://sso.example.com/auth"
    assert res.token_endpoint == "https://sso.example.com/token"
    assert res.jwks_uri == "https://sso.example.com/certs"
    assert res.error is None


@pytest.mark.asyncio
async def test_oidc_discovery_missing_fields() -> None:
    mock_client = AsyncMock()
    mock_client.fetch_configuration.return_value = {
        "authorization_endpoint": "https://sso.example.com/auth",
    }
    service = OIDCDiscoveryTester(discovery_client=mock_client)
    res = await service.test_oidc_discovery("https://sso.example.com")

    assert res.valid is False
    assert res.error is not None
    assert "token_endpoint" in res.error
    assert "jwks_uri" in res.error


@pytest.mark.asyncio
async def test_oidc_discovery_fetch_error() -> None:
    mock_client = AsyncMock()
    mock_client.fetch_configuration.side_effect = OIDCDiscoveryFetchError(
        "Connection timed out while reaching the Identity Provider."
    )
    service = OIDCDiscoveryTester(discovery_client=mock_client)
    res = await service.test_oidc_discovery("https://sso.example.com")

    assert res.valid is False
    assert res.error == "Connection timed out while reaching the Identity Provider."


@pytest.mark.asyncio
async def test_update_identity_provider_preserves_existing_secret_when_none() -> None:
    fernet_key = Fernet.generate_key()
    idp_id = uuid4()
    now = datetime.now(UTC)
    existing = IdentityProvider(
        id=idp_id,
        name="Okta",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://old.okta.com",
            "client_id": "old-cid",
            "client_secret_encrypted": "gAAAAABexisting_encrypted_secret",
            "scopes": "openid profile email",
            "groups_claim": "groups",
        },
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
        created_at=now,
        updated_at=now,
    )

    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = existing
    mock_repo.get_by_name.return_value = None
    mock_repo.update.side_effect = lambda p: p
    mock_audit_repo = AsyncMock()

    use_case = UpdateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=mock_audit_repo,
        encryption_key=fernet_key,
    )

    dto = UpdateIdentityProviderInput(
        name="Okta Updated",
        settings=OIDCSettingsInput(
            issuer_url="https://new.okta.com",
            client_id="new-cid",
            client_secret=None,
            scopes="openid email",
            groups_claim="roles",
        ),
        auto_login_enabled=True,
        enforce_sso=True,
    )
    result = await use_case.execute(idp_id, dto, actor_admin_id=uuid4())

    mock_repo.disable_all_autologin.assert_awaited_once_with(exclude_id=idp_id)
    assert (
        existing.settings["client_secret_encrypted"]
        == "gAAAAABexisting_encrypted_secret"
    )
    assert result.name == "Okta Updated"
    assert result.settings["has_client_secret"] is True
    assert result.settings["issuer_url"] == "https://new.okta.com"
    assert result.auto_login_enabled is True
    assert result.enforce_sso is True
    mock_audit_repo.log.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_identity_provider_reencrypts_new_secret() -> None:
    fernet_key = Fernet.generate_key()
    idp_id = uuid4()
    now = datetime.now(UTC)
    existing = IdentityProvider(
        id=idp_id,
        name="Okta",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://old.okta.com",
            "client_id": "old-cid",
            "client_secret_encrypted": "old_encrypted",
        },
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
        created_at=now,
        updated_at=now,
    )

    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = existing
    mock_repo.update.side_effect = lambda p: p

    use_case = UpdateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=AsyncMock(),
        encryption_key=fernet_key,
    )

    dto = UpdateIdentityProviderInput(
        settings=OIDCSettingsInput(
            issuer_url="https://old.okta.com",
            client_id="old-cid",
            client_secret="brand-new-secret",
        ),
    )
    result = await use_case.execute(idp_id, dto, actor_admin_id=uuid4())

    encrypted = existing.settings["client_secret_encrypted"]
    assert encrypted != "old_encrypted"
    assert decrypt_secret(encrypted, key=fernet_key) == "brand-new-secret"
    assert result.settings["has_client_secret"] is True


@pytest.mark.asyncio
async def test_update_identity_provider_not_found_raises() -> None:
    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = None
    use_case = UpdateIdentityProvider(
        idp_repo=mock_repo,
        audit_repository=AsyncMock(),
        encryption_key=Fernet.generate_key(),
    )
    with pytest.raises(IdentityProviderNotFoundError):
        await use_case.execute(
            uuid4(), UpdateIdentityProviderInput(name="X"), actor_admin_id=uuid4()
        )


@pytest.mark.asyncio
async def test_delete_identity_provider_success() -> None:
    idp_id = uuid4()
    existing = IdentityProvider(
        id=idp_id,
        name="Okta",
        type=IdPType.OIDC,
        settings={},
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
    )
    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = existing
    mock_repo.has_user_identities.return_value = False
    mock_audit_repo = AsyncMock()

    use_case = DeleteIdentityProvider(
        idp_repo=mock_repo, audit_repository=mock_audit_repo
    )
    result = await use_case.execute(idp_id, actor_admin_id=uuid4())

    assert result.id == idp_id
    assert result.name == "Okta"
    mock_repo.delete.assert_awaited_once_with(existing)
    mock_audit_repo.log.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_identity_provider_rejects_standalone_and_in_use() -> None:
    standalone = IdentityProvider(
        id=uuid4(),
        name="Local Authentication",
        type=IdPType.STANDALONE,
        settings={},
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
    )
    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = standalone
    use_case = DeleteIdentityProvider(idp_repo=mock_repo, audit_repository=AsyncMock())

    with pytest.raises(InvalidIdentityProviderDataError):
        await use_case.execute(standalone.id, actor_admin_id=uuid4())

    oidc_in_use = IdentityProvider(
        id=uuid4(),
        name="Okta",
        type=IdPType.OIDC,
        settings={},
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
    )
    mock_repo.get_by_id.return_value = oidc_in_use
    mock_repo.has_user_identities.return_value = True
    with pytest.raises(IdentityProviderInUseError):
        await use_case.execute(oidc_in_use.id, actor_admin_id=uuid4())


@pytest.mark.asyncio
async def test_initiate_oidc_login_stores_state_and_returns_redirect_url() -> None:
    from urllib.parse import parse_qs, urlsplit

    idp_id = uuid4()
    provider = IdentityProvider(
        id=idp_id,
        name="Google Workspace",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://accounts.google.com",
            "client_id": "google-client-123",
            "scopes": "openid profile email",
        },
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
    )

    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = provider

    mock_discovery = AsyncMock()
    mock_discovery.fetch_configuration.return_value = {
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_endpoint": "https://oauth2.googleapis.com/token",
        "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
    }

    mock_state_store = AsyncMock()

    use_case = InitiateOIDCLogin(
        idp_repo=mock_repo,
        discovery_client=mock_discovery,
        state_store=mock_state_store,
        redirect_uri="http://localhost:8000/api/v1/auth/oidc/callback",
        state_ttl_seconds=600,
    )

    redirect_url = await use_case.execute(idp_id=idp_id, tenant_slug="cbe")

    parsed = urlsplit(redirect_url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == (
        "https://accounts.google.com/o/oauth2/v2/auth"
    )
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["google-client-123"]
    assert qs["redirect_uri"] == ["http://localhost:8000/api/v1/auth/oidc/callback"]
    assert qs["response_type"] == ["code"]
    assert qs["scope"] == ["openid profile email"]
    state = qs["state"][0]
    nonce = qs["nonce"][0]
    assert len(state) > 16
    assert len(nonce) > 16

    mock_state_store.save_state.assert_awaited_once_with(
        state=state,
        tenant_slug="cbe",
        idp_id=idp_id,
        nonce=nonce,
        ttl_seconds=600,
    )


@pytest.mark.asyncio
async def test_initiate_oidc_login_inactive_or_missing_raises() -> None:
    idp_id = uuid4()
    mock_repo = AsyncMock()
    mock_repo.get_by_id.return_value = IdentityProvider(
        id=idp_id,
        name="Disabled OIDC",
        type=IdPType.OIDC,
        settings={"issuer_url": "https://accounts.google.com", "client_id": "cid"},
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=False,
    )

    use_case = InitiateOIDCLogin(
        idp_repo=mock_repo,
        discovery_client=AsyncMock(),
        state_store=AsyncMock(),
        redirect_uri="http://localhost:8000/api/v1/auth/oidc/callback",
    )

    with pytest.raises(IdentityProviderNotFoundError):
        await use_case.execute(idp_id=idp_id, tenant_slug="cbe")


@pytest.mark.asyncio
async def test_handle_oidc_callback_success_decrypts_secret_and_extracts_claims() -> (
    None
):
    fernet_key = Fernet.generate_key()
    encrypted_secret = encrypt_secret("my-google-secret", key=fernet_key)
    idp_id = uuid4()

    mock_state_store = AsyncMock()
    mock_state_store.consume_state.return_value = OIDCStateRecord(
        tenant_slug="cbe",
        idp_id=idp_id,
        nonce="expected-nonce-123",
    )
    mock_schema_switcher = AsyncMock()
    mock_idp_repo = AsyncMock()
    mock_idp_repo.get_by_id.return_value = IdentityProvider(
        id=idp_id,
        name="Google Workspace",
        type=IdPType.OIDC,
        settings={
            "issuer_url": "https://accounts.google.com",
            "client_id": "google-client-id",
            "client_secret_encrypted": encrypted_secret,
            "groups_claim": "roles",
        },
        auto_login_enabled=False,
        enforce_sso=False,
        is_active=True,
    )
    mock_discovery = AsyncMock()
    mock_discovery.fetch_configuration.return_value = {
        "issuer": "https://accounts.google.com",
        "token_endpoint": "https://oauth2.googleapis.com/token",
        "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
    }
    mock_token_client = AsyncMock()
    mock_token_client.exchange_code.return_value = {
        "access_token": "provider-access-token",
        "id_token": "signed.jwt.token",
    }
    mock_verifier = AsyncMock()
    mock_verifier.verify_id_token.return_value = {
        "sub": "google-sub-999",
        "email": "Alice@CBE.et",
        "name": "Alice Kebede",
        "roles": ["engineering", "admins"],
        "nonce": "expected-nonce-123",
    }

    mock_provisioning = AsyncMock()
    provisioned_user_id = uuid4()
    mock_provisioning.jit_provision_user.return_value = User(
        id=provisioned_user_id,
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=True,
    )
    mock_exchange_store = AsyncMock()

    use_case = HandleOIDCCallback(
        state_store=mock_state_store,
        schema_switcher=mock_schema_switcher,
        idp_repo=mock_idp_repo,
        discovery_client=mock_discovery,
        token_client=mock_token_client,
        id_token_verifier=mock_verifier,
        provisioning_repo=mock_provisioning,
        exchange_store=mock_exchange_store,
        encryption_key=fernet_key,
        redirect_uri="http://localhost:8000/api/v1/auth/oidc/callback",
        frontend_url="https://app.skyknow.io/",
    )

    redirect_url = await use_case.execute(code="auth-code-abc", state="state-xyz")

    mock_state_store.consume_state.assert_awaited_once_with("state-xyz")
    mock_schema_switcher.activate_tenant_schema.assert_awaited_once_with("cbe")
    mock_token_client.exchange_code.assert_awaited_once_with(
        token_endpoint="https://oauth2.googleapis.com/token",
        code="auth-code-abc",
        redirect_uri="http://localhost:8000/api/v1/auth/oidc/callback",
        client_id="google-client-id",
        client_secret="my-google-secret",
    )
    mock_verifier.verify_id_token.assert_awaited_once_with(
        id_token="signed.jwt.token",
        jwks_uri="https://www.googleapis.com/oauth2/v3/certs",
        issuer="https://accounts.google.com",
        client_id="google-client-id",
        nonce="expected-nonce-123",
    )
    mock_provisioning.jit_provision_user.assert_awaited_once_with(
        idp_id=idp_id,
        tenant_slug="cbe",
        sub="google-sub-999",
        email="alice@cbe.et",
        name="Alice Kebede",
        groups=["engineering", "admins"],
    )
    mock_exchange_store.save_exchange_code.assert_awaited_once()
    save_kwargs = mock_exchange_store.save_exchange_code.call_args.kwargs
    assert save_kwargs["user_id"] == provisioned_user_id
    assert save_kwargs["tenant_slug"] == "cbe"
    assert save_kwargs["onboarding_required"] is True
    assert save_kwargs["ttl_seconds"] == 60
    assert redirect_url == (
        f"https://app.skyknow.io/auth/sso-callback?code={save_kwargs['code']}"
    )


@pytest.mark.asyncio
async def test_handle_oidc_callback_invalid_or_reused_state_raises() -> None:
    mock_state_store = AsyncMock()
    mock_state_store.consume_state.return_value = None

    use_case = HandleOIDCCallback(
        state_store=mock_state_store,
        schema_switcher=AsyncMock(),
        idp_repo=AsyncMock(),
        discovery_client=AsyncMock(),
        token_client=AsyncMock(),
        id_token_verifier=AsyncMock(),
        provisioning_repo=AsyncMock(),
        exchange_store=AsyncMock(),
        encryption_key=Fernet.generate_key(),
        redirect_uri="http://localhost:8000/api/v1/auth/oidc/callback",
        frontend_url="https://app.skyknow.io",
    )

    with pytest.raises(OIDCCallbackError, match="invalid, expired, or already used"):
        await use_case.execute(code="auth-code", state="reused-state")


def test_pyjwt_id_token_verifier_validates_rs256_and_nonce() -> None:
    from datetime import timedelta
    from types import SimpleNamespace
    from unittest.mock import patch

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.modules.identity.infrastructure.identity_providers import (
        PyJWTOIDCIdTokenVerifier,
    )

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    now = datetime.now(UTC)
    payload = {
        "iss": "https://accounts.google.com",
        "aud": "client-123",
        "sub": "user-42",
        "email": "user@example.com",
        "nonce": "nonce-abc",
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    token = jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "k1"})

    verifier = PyJWTOIDCIdTokenVerifier()
    with patch(
        "app.modules.identity.infrastructure.identity_providers.jwt.PyJWKClient"
    ) as mock_jwk_cls:
        mock_jwk_cls.return_value.get_signing_key_from_jwt.return_value = (
            SimpleNamespace(key=public_key)
        )
        decoded = verifier._verify_sync(
            id_token=token,
            jwks_uri="https://accounts.google.com/certs",
            issuer="https://accounts.google.com",
            client_id="client-123",
            nonce="nonce-abc",
        )
        assert decoded["sub"] == "user-42"

        with pytest.raises(OIDCIdTokenVerificationError, match="nonce"):
            verifier._verify_sync(
                id_token=token,
                jwks_uri="https://accounts.google.com/certs",
                issuer="https://accounts.google.com",
                client_id="client-123",
                nonce="wrong-nonce",
            )


@pytest.mark.asyncio
async def test_resolve_group_mapping_empty_and_priority_resolution() -> None:
    from unittest.mock import MagicMock

    from app.modules.identity.infrastructure.identity_providers import (
        resolve_group_mapping,
    )

    db = AsyncMock()
    assert await resolve_group_mapping(db, uuid4(), []) == (None, None)
    db.execute.assert_not_called()

    org_1 = uuid4()
    role_2 = uuid4()
    mock_result = MagicMock()
    # Row 1 (priority 10): role-only mapping; Row 2 (priority 20): org-unit mapping
    mock_result.all.return_value = [(None, role_2), (org_1, uuid4())]
    db.execute.return_value = mock_result

    resolved_org, resolved_role = await resolve_group_mapping(
        db, uuid4(), ["admins", "engineering"]
    )
    assert resolved_org == org_1
    assert resolved_role == role_2


@pytest.mark.asyncio
async def test_jit_provision_user_all_three_cases() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch

    from app.modules.identity.domain.models import UserIdentity
    from app.modules.identity.infrastructure.identity_providers import (
        jit_provision_user,
    )

    idp_id = uuid4()
    claims = SimpleNamespace(
        idp_id=idp_id,
        sub="sub-123",
        email="alice@cbe.et",
        name="Alice Kebede",
        groups=["engineering"],
    )

    # Case 1: Returning SSO user (active -> updates last_login_at and commits)
    db_returning = AsyncMock()
    returning_user = User(
        id=uuid4(),
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=False,
    )
    r1 = MagicMock()
    r1.scalar_one_or_none.return_value = returning_user
    db_returning.execute.side_effect = [r1, MagicMock()]
    result_user = await jit_provision_user(db_returning, claims)
    assert result_user is returning_user
    assert result_user.last_login_at is not None
    db_returning.commit.assert_awaited_once()

    # Case 1 disabled -> 403
    db_disabled = AsyncMock()
    disabled_user = User(
        id=uuid4(),
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.DISABLED,
    )
    r_dis = MagicMock()
    r_dis.scalar_one_or_none.return_value = disabled_user
    db_disabled.execute.return_value = r_dis
    with pytest.raises(TenantUserDisabledError):
        await jit_provision_user(db_disabled, claims)

    # Case 2: Existing user by email (account linking)
    db_link = AsyncMock()
    existing_user = User(
        id=uuid4(),
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=False,
    )
    r_none = MagicMock()
    r_none.scalar_one_or_none.return_value = None
    r_existing = MagicMock()
    r_existing.scalar_one_or_none.return_value = existing_user
    db_link.execute.side_effect = [r_none, r_existing, MagicMock(), MagicMock()]
    linked_user = await jit_provision_user(db_link, claims)
    assert linked_user is existing_user
    db_link.commit.assert_awaited_once()

    # Case 3: Brand-new user (JIT create with no org unit & no mapped role -> defaults to cached 'viewer' role)
    from app.modules.identity.application.errors import SystemRoleNotFoundError

    db_new = AsyncMock()
    db_new.add = MagicMock()
    r_none_1 = MagicMock()
    r_none_1.scalar_one_or_none.return_value = None
    r_none_2 = MagicMock()
    r_none_2.scalar_one_or_none.return_value = None
    db_new.execute.side_effect = [r_none_1, r_none_2]

    viewer_role_id = uuid4()
    mock_role_repo = AsyncMock()
    mock_role_repo.get_all.return_value = [
        RoleRecord(id=uuid4(), name="admin", scope="company", is_system=True),
        RoleRecord(id=viewer_role_id, name="viewer", scope="own_unit", is_system=True),
    ]
    with patch(
        "app.modules.identity.infrastructure.identity_providers.resolve_group_mapping",
        new=AsyncMock(return_value=(None, None)),
    ):
        created = await jit_provision_user(
            db_new,
            claims,
            role_repository=mock_role_repo,
            tenant_slug="cbe",
        )

    assert created.email == "alice@cbe.et"
    assert created.status == UserStatus.ACTIVE
    assert created.onboarding_required is True
    assert created.role_id == viewer_role_id
    assert created.organisation_unit_id is None
    mock_role_repo.get_all.assert_awaited_once_with(subdomain="cbe")
    assert db_new.add.call_count == 2
    added_identity = db_new.add.call_args_list[1].args[0]
    assert isinstance(added_identity, UserIdentity)
    assert added_identity.password_hash is None
    assert added_identity.provider_user_id == "sub-123"
    db_new.commit.assert_awaited_once()

    # Case 3 missing viewer role -> raises SystemRoleNotFoundError
    db_missing_role = AsyncMock()
    r_m1 = MagicMock()
    r_m1.scalar_one_or_none.return_value = None
    r_m2 = MagicMock()
    r_m2.scalar_one_or_none.return_value = None
    db_missing_role.execute.side_effect = [r_m1, r_m2]
    mock_empty_role_repo = AsyncMock()
    mock_empty_role_repo.get_all.return_value = []
    with (
        patch(
            "app.modules.identity.infrastructure.identity_providers.resolve_group_mapping",
            new=AsyncMock(return_value=(None, None)),
        ),
        pytest.raises(SystemRoleNotFoundError, match="viewer"),
    ):
        await jit_provision_user(
            db_missing_role,
            claims,
            role_repository=mock_empty_role_repo,
            tenant_slug="cbe",
        )


@pytest.mark.asyncio
async def test_exchange_oidc_code_issues_tokens_and_rejects_expired() -> None:
    user_id = uuid4()
    role_id = uuid4()
    org_unit_id = uuid4()

    mock_exchange_store = AsyncMock()
    mock_exchange_store.consume_exchange_code.return_value = OIDCExchangeRecord(
        user_id=user_id,
        tenant_slug="cbe",
        onboarding_required=False,
    )
    mock_schema_switcher = AsyncMock()
    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id.return_value = User(
        id=user_id,
        organisation_unit_id=org_unit_id,
        role_id=role_id,
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=False,
        role=Role(id=role_id, name="member", scope="unit_and_below"),  # type: ignore[arg-type]
    )
    mock_refresh_repo = AsyncMock()
    mock_role_repo = AsyncMock()
    mock_role_repo.get_by_id.return_value = RoleRecord(
        id=role_id, name="admin", scope="tenant"
    )

    use_case = ExchangeOIDCCode(
        exchange_store=mock_exchange_store,
        schema_switcher=mock_schema_switcher,
        user_repository=mock_user_repo,
        refresh_token_repository=mock_refresh_repo,
        role_repository=mock_role_repo,
        access_token_ttl_seconds=900,
        refresh_token_ttl_seconds=86400,
        jwt_secret_key="test-secret-key-at-least-32-bytes-long",
        jwt_algorithm="HS256",
    )

    result = await use_case.execute(code="one-time-code")
    mock_exchange_store.consume_exchange_code.assert_awaited_once_with("one-time-code")
    mock_schema_switcher.activate_tenant_schema.assert_awaited_once_with("cbe")
    mock_refresh_repo.revoke_all_for_user.assert_awaited_once_with(user_id)
    mock_refresh_repo.store_refresh_token.assert_awaited_once()
    assert result.onboarding_required is False
    assert result.login_result.user.id == user_id
    assert result.login_result.user.is_admin is True
    assert result.login_result.current_generation == 1
    assert result.login_result.access_token

    # Reused/expired code -> 400 OIDCExchangeError
    mock_exchange_store.consume_exchange_code.return_value = None
    with pytest.raises(OIDCExchangeError, match="invalid or expired"):
        await use_case.execute(code="one-time-code")


@pytest.mark.asyncio
async def test_complete_onboarding_guards_and_updates_user() -> None:
    from types import SimpleNamespace

    from app.core.security import decode_access_token
    from app.modules.identity.application.auth import CompleteOnboarding
    from app.modules.identity.application.errors import (
        OnboardingAlreadyCompletedError,
        OrganisationUnitNotFoundError,
    )

    user_id = uuid4()
    org_unit_id = uuid4()
    viewer_role_id = uuid4()
    secret = "test-secret-key-at-least-32-bytes-long"

    mock_user_repo = AsyncMock()
    mock_unit_repo = AsyncMock()
    mock_refresh_repo = AsyncMock()
    mock_role_repo = AsyncMock()
    mock_role_repo.get_by_id.return_value = RoleRecord(
        id=viewer_role_id, name="viewer", scope="own_unit", is_system=True
    )
    use_case = CompleteOnboarding(
        user_repository=mock_user_repo,
        unit_repository=mock_unit_repo,
        refresh_token_repository=mock_refresh_repo,
        role_repository=mock_role_repo,
        access_token_ttl_seconds=900,
        refresh_token_ttl_seconds=86400,
        jwt_secret_key=secret,
        jwt_algorithm="HS256",
    )

    # 1. Success when onboarding_required is True and org unit exists
    mock_user_repo.get_by_id.return_value = User(
        id=user_id,
        role_id=viewer_role_id,
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=True,
    )
    mock_unit_repo.get_by_id.return_value = SimpleNamespace(id=org_unit_id)

    result = await use_case.execute(
        user_id=user_id, organisation_unit_id=org_unit_id, subdomain="cbe"
    )
    assert result.user.organisation_unit_id == org_unit_id
    assert result.user.role == "viewer"
    decoded = decode_access_token(
        result.access_token, secret_key=secret, algorithm="HS256"
    )
    assert decoded["org_unit_id"] == str(org_unit_id)
    assert decoded["onboarding_required"] is False
    mock_user_repo.complete_onboarding.assert_awaited_once()
    call_kwargs = mock_user_repo.complete_onboarding.call_args.kwargs
    assert call_kwargs["user_id"] == user_id
    assert call_kwargs["organisation_unit_id"] == org_unit_id

    # 2. Guard: onboarding_required is False -> 403 OnboardingAlreadyCompletedError
    mock_user_repo.get_by_id.return_value = User(
        id=user_id,
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=False,
    )
    with pytest.raises(OnboardingAlreadyCompletedError):
        await use_case.execute(
            user_id=user_id, organisation_unit_id=org_unit_id, subdomain="cbe"
        )

    # 3. Missing org unit -> 404 OrganisationUnitNotFoundError
    mock_user_repo.get_by_id.return_value = User(
        id=user_id,
        name="Alice Kebede",
        email="alice@cbe.et",
        status=UserStatus.ACTIVE,
        onboarding_required=True,
    )
    mock_unit_repo.get_by_id.return_value = None
    with pytest.raises(OrganisationUnitNotFoundError):
        await use_case.execute(
            user_id=user_id, organisation_unit_id=org_unit_id, subdomain="cbe"
        )
