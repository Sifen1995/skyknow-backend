import secrets
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from app.core.crypto import decrypt_secret, encrypt_secret
from app.modules.identity.application.auth import issue_tenant_login_tokens
from app.modules.identity.application.dtos import (
    CreateIdentityProviderInput,
    DeleteIdentityProviderResult,
    IdPDetailDTO,
    OIDCExchangeResult,
    OIDCTestResult,
    PublicSSOProviderDTO,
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
from app.modules.identity.domain.enums import IdPType, UserStatus
from app.modules.identity.domain.models import AuditLog, IdentityProvider
from app.modules.identity.domain.repository import (
    AuditLogRepository,
    IdentityProviderRepository,
    OIDCDiscoveryClient,
    OIDCDiscoveryFetchError,
    OIDCExchangeStore,
    OIDCIdTokenVerificationError,
    OIDCIdTokenVerifier,
    OIDCProvisioningPort,
    OIDCStateStore,
    OIDCTokenClient,
    OIDCTokenExchangeError,
    TenantRefreshTokenRepository,
    TenantRoleRepository,
    TenantSchemaSwitcher,
    TenantUserRepository,
)


def mask_idp_settings(
    idp_type: str, raw_settings: dict[str, Any] | None
) -> dict[str, Any]:
    """Strip any raw/encrypted client_secret from settings and expose has_client_secret for OIDC."""
    settings = dict(raw_settings) if isinstance(raw_settings, dict) else {}

    if idp_type == IdPType.OIDC or idp_type == "oidc":
        has_secret = bool(
            settings.get("client_secret_encrypted")
            or settings.get("client_secret_enc")
            or settings.get("client_secret")
        )
        return {
            "issuer_url": str(settings.get("issuer_url", "")),
            "client_id": str(settings.get("client_id", "")),
            "has_client_secret": has_secret,
            "scopes": str(settings.get("scopes", "openid profile email")),
            "groups_claim": str(settings.get("groups_claim", "groups")),
        }

    return {
        key: value
        for key, value in settings.items()
        if "secret" not in key.lower() and "password" not in key.lower()
    }


def to_idp_detail_dto(provider: IdentityProvider) -> IdPDetailDTO:
    """Convert an IdentityProvider ORM entity into a masked IdPDetailDTO."""
    return IdPDetailDTO(
        id=provider.id,
        name=provider.name,
        type=str(provider.type),
        settings=mask_idp_settings(str(provider.type), provider.settings),
        auto_login_enabled=provider.auto_login_enabled,
        is_active=provider.is_active,
        enforce_sso=provider.enforce_sso,
        created_at=provider.created_at,
        updated_at=provider.updated_at,
    )


class ListIdentityProviders:
    """Use case for listing all configured identity providers in the active tenant schema."""

    def __init__(self, idp_repo: IdentityProviderRepository) -> None:
        self._idp_repo = idp_repo

    async def execute(self) -> list[IdPDetailDTO]:
        providers = await self._idp_repo.list_all()
        return [to_idp_detail_dto(provider) for provider in providers]


class CreateIdentityProvider:
    """Use case for creating a new OIDC identity provider in the active tenant schema."""

    def __init__(
        self,
        idp_repo: IdentityProviderRepository,
        audit_repository: AuditLogRepository,
        encryption_key: bytes | str,
    ) -> None:
        self._idp_repo = idp_repo
        self._audit_repo = audit_repository
        self._encryption_key = encryption_key

    async def execute(
        self,
        input_dto: CreateIdentityProviderInput,
        *,
        actor_admin_id: UUID,
    ) -> IdPDetailDTO:
        clean_name = input_dto.name.strip()
        if len(clean_name) < 2:
            raise InvalidIdentityProviderDataError(
                "Identity provider name must be at least 2 characters."
            )

        if input_dto.type != IdPType.OIDC and input_dto.type != "oidc":
            raise InvalidIdentityProviderDataError(
                f"Unsupported identity provider type '{input_dto.type}'. Only 'oidc' is supported."
            )

        existing = await self._idp_repo.get_by_name(clean_name)
        if existing is not None:
            raise IdentityProviderAlreadyExistsError(
                f"An identity provider named '{clean_name}' already exists."
            )

        if input_dto.auto_login_enabled and input_dto.is_active:
            await self._idp_repo.disable_all_autologin()

        issuer_url = str(input_dto.settings.issuer_url).strip()
        client_id = input_dto.settings.client_id.strip()
        scopes = input_dto.settings.scopes.strip() or "openid profile email"
        groups_claim = input_dto.settings.groups_claim.strip() or "groups"

        settings_payload: dict[str, Any] = {
            "issuer_url": issuer_url,
            "client_id": client_id,
            "scopes": scopes,
            "groups_claim": groups_claim,
        }
        if input_dto.settings.client_secret is not None:
            clean_secret = input_dto.settings.client_secret.strip()
            if clean_secret:
                settings_payload["client_secret_encrypted"] = encrypt_secret(
                    clean_secret,
                    key=self._encryption_key,
                )

        provider = IdentityProvider(
            name=clean_name,
            type=IdPType.OIDC,
            settings=settings_payload,
            auto_login_enabled=input_dto.auto_login_enabled,
            enforce_sso=input_dto.enforce_sso,
            is_active=input_dto.is_active,
        )
        created = await self._idp_repo.create(provider)

        await self._audit_repo.log(
            AuditLog(
                tenant_admin_id=actor_admin_id,
                action="identity_provider.created",
                target_type="identity_provider",
                target_id=created.id,
                audit_metadata={
                    "name": created.name,
                    "type": str(created.type),
                    "auto_login_enabled": created.auto_login_enabled,
                    "enforce_sso": created.enforce_sso,
                },
            )
        )

        return to_idp_detail_dto(created)


class OIDCDiscoveryTester:
    """Use case for testing OIDC discovery connectivity and required metadata fields."""

    def __init__(self, discovery_client: OIDCDiscoveryClient) -> None:
        self._discovery_client = discovery_client

    async def test_oidc_discovery(self, issuer_url: str) -> OIDCTestResult:
        try:
            data = await self._discovery_client.fetch_configuration(issuer_url)
        except OIDCDiscoveryFetchError as exc:
            return OIDCTestResult(valid=False, error=str(exc))

        auth_endpoint = data.get("authorization_endpoint")
        token_endpoint = data.get("token_endpoint")
        jwks_uri = data.get("jwks_uri")

        missing = [
            name
            for name, val in [
                ("authorization_endpoint", auth_endpoint),
                ("token_endpoint", token_endpoint),
                ("jwks_uri", jwks_uri),
            ]
            if not val
        ]

        if missing:
            return OIDCTestResult(
                valid=False,
                error=f"Discovery document is missing required fields: {', '.join(missing)}",
            )

        return OIDCTestResult(
            valid=True,
            issuer=data.get("issuer"),
            authorization_endpoint=auth_endpoint,
            token_endpoint=token_endpoint,
            jwks_uri=jwks_uri,
        )


class UpdateIdentityProvider:
    """Use case for partially updating an identity provider configuration."""

    def __init__(
        self,
        idp_repo: IdentityProviderRepository,
        audit_repository: AuditLogRepository,
        encryption_key: bytes | str,
    ) -> None:
        self._idp_repo = idp_repo
        self._audit_repo = audit_repository
        self._encryption_key = encryption_key

    async def execute(
        self,
        idp_id: UUID,
        input_dto: UpdateIdentityProviderInput,
        *,
        actor_admin_id: UUID,
    ) -> IdPDetailDTO:
        provider = await self._idp_repo.get_by_id(idp_id)
        if provider is None:
            raise IdentityProviderNotFoundError(
                f"Identity provider with id '{idp_id}' was not found."
            )

        is_standalone = (
            provider.type == IdPType.STANDALONE or str(provider.type) == "standalone"
        )
        if is_standalone:
            if input_dto.auto_login_enabled is True:
                raise InvalidIdentityProviderDataError(
                    "Auto-login cannot be enabled on the standalone identity provider."
                )
            if input_dto.settings is not None:
                raise InvalidIdentityProviderDataError(
                    "OIDC settings cannot be configured on the standalone identity provider."
                )

        if input_dto.name is not None:
            clean_name = input_dto.name.strip()
            if len(clean_name) < 2:
                raise InvalidIdentityProviderDataError(
                    "Identity provider name must be at least 2 characters."
                )
            if clean_name.lower() != provider.name.lower():
                existing = await self._idp_repo.get_by_name(clean_name)
                if existing is not None and existing.id != provider.id:
                    raise IdentityProviderAlreadyExistsError(
                        f"An identity provider named '{clean_name}' already exists."
                    )
            provider.name = clean_name

        new_auto_login = (
            input_dto.auto_login_enabled
            if input_dto.auto_login_enabled is not None
            else provider.auto_login_enabled
        )
        new_is_active = (
            input_dto.is_active
            if input_dto.is_active is not None
            else provider.is_active
        )
        if (
            new_auto_login
            and new_is_active
            and not (provider.auto_login_enabled and provider.is_active)
        ):
            await self._idp_repo.disable_all_autologin(exclude_id=provider.id)

        if input_dto.settings is not None:
            existing_settings = (
                dict(provider.settings) if isinstance(provider.settings, dict) else {}
            )
            new_settings: dict[str, Any] = {
                "issuer_url": str(input_dto.settings.issuer_url).strip(),
                "client_id": input_dto.settings.client_id.strip(),
                "scopes": input_dto.settings.scopes.strip() or "openid profile email",
                "groups_claim": input_dto.settings.groups_claim.strip() or "groups",
            }
            if input_dto.settings.client_secret is not None:
                clean_secret = input_dto.settings.client_secret.strip()
                if clean_secret:
                    new_settings["client_secret_encrypted"] = encrypt_secret(
                        clean_secret,
                        key=self._encryption_key,
                    )
            else:
                # Preserve existing encrypted secret when client_secret is None
                preserved = existing_settings.get(
                    "client_secret_encrypted"
                ) or existing_settings.get("client_secret_enc")
                if preserved:
                    new_settings["client_secret_encrypted"] = preserved

            provider.settings = new_settings

        if input_dto.auto_login_enabled is not None:
            provider.auto_login_enabled = input_dto.auto_login_enabled
        if input_dto.is_active is not None:
            provider.is_active = input_dto.is_active
        if input_dto.enforce_sso is not None:
            provider.enforce_sso = input_dto.enforce_sso

        updated = await self._idp_repo.update(provider)

        await self._audit_repo.log(
            AuditLog(
                tenant_admin_id=actor_admin_id,
                action="identity_provider.updated",
                target_type="identity_provider",
                target_id=updated.id,
                audit_metadata={
                    "name": updated.name,
                    "type": str(updated.type),
                    "auto_login_enabled": updated.auto_login_enabled,
                    "is_active": updated.is_active,
                    "enforce_sso": updated.enforce_sso,
                },
            )
        )

        return to_idp_detail_dto(updated)


class DeleteIdentityProvider:
    """Use case for deleting a configured identity provider."""

    def __init__(
        self,
        idp_repo: IdentityProviderRepository,
        audit_repository: AuditLogRepository,
    ) -> None:
        self._idp_repo = idp_repo
        self._audit_repo = audit_repository

    async def execute(
        self,
        idp_id: UUID,
        *,
        actor_admin_id: UUID,
    ) -> DeleteIdentityProviderResult:
        provider = await self._idp_repo.get_by_id(idp_id)
        if provider is None:
            raise IdentityProviderNotFoundError(
                f"Identity provider with id '{idp_id}' was not found."
            )

        if provider.type == IdPType.STANDALONE or str(provider.type) == "standalone":
            raise InvalidIdentityProviderDataError(
                "Cannot delete the built-in standalone identity provider."
            )

        if await self._idp_repo.has_user_identities(provider.id):
            raise IdentityProviderInUseError(
                f"Cannot delete identity provider '{provider.name}' because user identities are linked to it."
            )

        idp_name = provider.name
        idp_type = str(provider.type)
        await self._idp_repo.delete(provider)

        await self._audit_repo.log(
            AuditLog(
                tenant_admin_id=actor_admin_id,
                action="identity_provider.deleted",
                target_type="identity_provider",
                target_id=idp_id,
                audit_metadata={
                    "name": idp_name,
                    "type": idp_type,
                },
            )
        )

        return DeleteIdentityProviderResult(
            id=idp_id,
            name=idp_name,
            message=f"Identity provider '{idp_name}' successfully deleted.",
        )


class ListPublicSSOProviders:
    """Use case for listing active identity providers with public metadata only."""

    def __init__(self, idp_repo: IdentityProviderRepository) -> None:
        self._idp_repo = idp_repo

    async def execute(self) -> list[PublicSSOProviderDTO]:
        providers = await self._idp_repo.list_active()
        return [
            PublicSSOProviderDTO(
                id=provider.id,
                name=provider.name,
                type=str(provider.type),
                auto_login_enabled=provider.auto_login_enabled,
                enforce_sso=provider.enforce_sso,
            )
            for provider in providers
        ]


class InitiateOIDCLogin:
    """Use case for initiating OIDC Authorization Code flow with CSRF state & nonce."""

    def __init__(
        self,
        idp_repo: IdentityProviderRepository,
        discovery_client: OIDCDiscoveryClient,
        state_store: OIDCStateStore,
        redirect_uri: str,
        state_ttl_seconds: int = 600,
    ) -> None:
        self._idp_repo = idp_repo
        self._discovery_client = discovery_client
        self._state_store = state_store
        self._redirect_uri = redirect_uri
        self._state_ttl_seconds = state_ttl_seconds

    async def execute(self, *, idp_id: UUID, tenant_slug: str) -> str:
        provider = await self._idp_repo.get_by_id(idp_id)
        if provider is None or not provider.is_active:
            raise IdentityProviderNotFoundError(
                f"Active identity provider with id '{idp_id}' was not found."
            )

        if provider.type != IdPType.OIDC and str(provider.type) != "oidc":
            raise InvalidIdentityProviderDataError(
                f"Identity provider '{provider.name}' is not an OIDC provider."
            )

        settings = provider.settings if isinstance(provider.settings, dict) else {}
        issuer_url = str(settings.get("issuer_url", "")).strip()
        client_id = str(settings.get("client_id", "")).strip()
        scopes = str(settings.get("scopes") or "openid profile email").strip()

        if not issuer_url or not client_id:
            raise InvalidIdentityProviderDataError(
                f"OIDC identity provider '{provider.name}' is missing issuer_url or client_id."
            )

        try:
            discovery = await self._discovery_client.fetch_configuration(issuer_url)
        except OIDCDiscoveryFetchError as exc:
            raise InvalidIdentityProviderDataError(
                f"Failed to fetch OIDC discovery configuration: {exc}"
            ) from exc

        authorization_endpoint = discovery.get("authorization_endpoint")
        if not authorization_endpoint or not isinstance(authorization_endpoint, str):
            raise InvalidIdentityProviderDataError(
                "OIDC discovery document is missing 'authorization_endpoint'."
            )

        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)

        await self._state_store.save_state(
            state=state,
            tenant_slug=tenant_slug,
            idp_id=provider.id,
            nonce=nonce,
            ttl_seconds=self._state_ttl_seconds,
        )

        parsed = urlsplit(authorization_endpoint)
        query_params = dict(parse_qsl(parsed.query))
        query_params.update(
            {
                "client_id": client_id,
                "redirect_uri": self._redirect_uri,
                "response_type": "code",
                "scope": scopes,
                "state": state,
                "nonce": nonce,
            }
        )
        return urlunsplit(
            (
                parsed.scheme,
                parsed.netloc,
                parsed.path,
                urlencode(query_params),
                parsed.fragment,
            )
        )


class HandleOIDCCallback:
    """Use case for handling the OIDC Authorization Code callback."""

    def __init__(
        self,
        *,
        state_store: OIDCStateStore,
        schema_switcher: TenantSchemaSwitcher,
        idp_repo: IdentityProviderRepository,
        discovery_client: OIDCDiscoveryClient,
        token_client: OIDCTokenClient,
        id_token_verifier: OIDCIdTokenVerifier,
        provisioning_repo: OIDCProvisioningPort,
        exchange_store: OIDCExchangeStore,
        encryption_key: bytes | str,
        redirect_uri: str,
        frontend_url: str,
    ) -> None:
        self._state_store = state_store
        self._schema_switcher = schema_switcher
        self._idp_repo = idp_repo
        self._discovery_client = discovery_client
        self._token_client = token_client
        self._id_token_verifier = id_token_verifier
        self._provisioning_repo = provisioning_repo
        self._exchange_store = exchange_store
        self._encryption_key = encryption_key
        self._redirect_uri = redirect_uri
        self._frontend_url = frontend_url

    async def execute(self, *, code: str, state: str) -> str:
        clean_code = code.strip()
        clean_state = state.strip()
        if not clean_code or not clean_state:
            raise OIDCCallbackError("Missing OIDC authorization code or state.")

        # 1. Atomically look up and delete oidc:state:{state} (one-time use)
        state_record = await self._state_store.consume_state(clean_state)
        if state_record is None:
            raise OIDCCallbackError("OIDC state is invalid, expired, or already used.")

        # 2. Activate tenant schema from trusted Redis state (never from URL params)
        await self._schema_switcher.activate_tenant_schema(state_record.tenant_slug)

        # 3. Load active OIDC IdP configuration
        provider = await self._idp_repo.get_by_id(state_record.idp_id)
        if provider is None or not provider.is_active:
            raise IdentityProviderNotFoundError(
                f"Active identity provider '{state_record.idp_id}' was not found."
            )
        if provider.type != IdPType.OIDC and str(provider.type) != "oidc":
            raise InvalidIdentityProviderDataError(
                f"Identity provider '{provider.name}' is not an OIDC provider."
            )

        settings = provider.settings if isinstance(provider.settings, dict) else {}
        issuer_url = str(settings.get("issuer_url", "")).strip()
        client_id = str(settings.get("client_id", "")).strip()
        groups_claim = str(settings.get("groups_claim") or "groups").strip()
        if not issuer_url or not client_id:
            raise InvalidIdentityProviderDataError(
                f"OIDC identity provider '{provider.name}' is missing issuer_url or client_id."
            )

        # 4. Decrypt client_secret_encrypted in memory if present
        encrypted_secret = settings.get("client_secret_encrypted") or settings.get(
            "client_secret_enc"
        )
        client_secret: str | None = None
        if isinstance(encrypted_secret, str) and encrypted_secret.strip():
            try:
                client_secret = decrypt_secret(
                    encrypted_secret.strip(), key=self._encryption_key
                )
            except Exception as exc:
                raise OIDCCallbackError(
                    "Failed to decrypt Identity Provider client secret."
                ) from exc

        # 5. Discover token_endpoint and jwks_uri
        try:
            discovery = await self._discovery_client.fetch_configuration(issuer_url)
        except OIDCDiscoveryFetchError as exc:
            raise OIDCCallbackError(
                f"Failed to fetch OIDC discovery configuration: {exc}"
            ) from exc

        token_endpoint = discovery.get("token_endpoint")
        jwks_uri = discovery.get("jwks_uri")
        if (
            not token_endpoint
            or not isinstance(token_endpoint, str)
            or not jwks_uri
            or not isinstance(jwks_uri, str)
        ):
            raise OIDCCallbackError(
                "OIDC discovery document is missing token_endpoint or jwks_uri."
            )

        # 6. Exchange authorization code for tokens
        try:
            token_payload = await self._token_client.exchange_code(
                token_endpoint=token_endpoint,
                code=clean_code,
                redirect_uri=self._redirect_uri,
                client_id=client_id,
                client_secret=client_secret,
            )
        except OIDCTokenExchangeError as exc:
            raise OIDCCallbackError(str(exc)) from exc

        id_token = token_payload.get("id_token")
        if not id_token or not isinstance(id_token, str):
            raise OIDCCallbackError("IdP token response did not include an id_token.")

        # 7. Verify ID token signature & claims (RS256/ES256, iss, aud, exp, nonce)
        expected_issuer = issuer_url.rstrip("/")
        if discovery.get("issuer") == issuer_url:
            expected_issuer = issuer_url

        try:
            claims = await self._id_token_verifier.verify_id_token(
                id_token=id_token,
                jwks_uri=jwks_uri,
                issuer=expected_issuer,
                client_id=client_id,
                nonce=state_record.nonce,
            )
        except OIDCIdTokenVerificationError as exc:
            raise OIDCCallbackError(str(exc)) from exc

        # 8. Extract normalized identity claims for JIT provisioning & group mapping
        sub = str(claims.get("sub") or "").strip()
        email = str(claims.get("email") or "").strip().lower()
        name = str(
            claims.get("name") or claims.get("preferred_username") or email
        ).strip()
        if not sub or not email:
            raise OIDCCallbackError(
                "ID token is missing required 'sub' or 'email' claim."
            )

        raw_groups = claims.get(groups_claim)
        if raw_groups is None:
            raw_groups = claims.get("groups")
        if raw_groups is None:
            raw_groups = claims.get("roles")
        if isinstance(raw_groups, list):
            groups = [
                str(g).strip() for g in raw_groups if g is not None and str(g).strip()
            ]
        elif isinstance(raw_groups, str) and raw_groups.strip():
            groups = [raw_groups.strip()]
        else:
            groups = []

        # 9. JIT provision or link user atomically
        user = await self._provisioning_repo.jit_provision_user(
            idp_id=provider.id,
            tenant_slug=state_record.tenant_slug,
            sub=sub,
            email=email,
            name=name,
            groups=groups,
        )

        # 10. Issue cryptographic one-time exchange code (60s TTL) & redirect to frontend
        exchange_code = secrets.token_urlsafe(32)
        await self._exchange_store.save_exchange_code(
            code=exchange_code,
            user_id=user.id,
            tenant_slug=state_record.tenant_slug,
            onboarding_required=user.onboarding_required,
            ttl_seconds=60,
        )
        return (
            f"{self._frontend_url.rstrip('/')}/auth/sso-callback?code={exchange_code}"
        )


class ExchangeOIDCCode:
    """Use case for exchanging a one-time OIDC code for SkyKnow session tokens."""

    def __init__(
        self,
        *,
        exchange_store: OIDCExchangeStore,
        schema_switcher: TenantSchemaSwitcher,
        user_repository: TenantUserRepository,
        refresh_token_repository: TenantRefreshTokenRepository,
        role_repository: TenantRoleRepository | None,
        access_token_ttl_seconds: int,
        refresh_token_ttl_seconds: int,
        jwt_secret_key: str,
        jwt_algorithm: str,
    ) -> None:
        self._exchange_store = exchange_store
        self._schema_switcher = schema_switcher
        self._user_repo = user_repository
        self._refresh_token_repo = refresh_token_repository
        self._role_repo = role_repository
        self._access_token_ttl_seconds = access_token_ttl_seconds
        self._refresh_token_ttl_seconds = refresh_token_ttl_seconds
        self._jwt_secret_key = jwt_secret_key
        self._jwt_algorithm = jwt_algorithm

    async def execute(self, *, code: str) -> OIDCExchangeResult:
        clean_code = code.strip()
        if not clean_code:
            raise OIDCExchangeError("OIDC exchange code is required.")

        record = await self._exchange_store.consume_exchange_code(clean_code)
        if record is None:
            raise OIDCExchangeError("OIDC exchange code is invalid or expired.")

        await self._schema_switcher.activate_tenant_schema(record.tenant_slug)

        user = await self._user_repo.get_by_id(record.user_id)
        if user is None:
            raise OIDCExchangeError(
                "User associated with OIDC exchange code was not found."
            )
        if user.status == UserStatus.DISABLED or str(user.status) == "disabled":
            raise TenantUserDisabledError("Your user account has been disabled")

        login_result = await issue_tenant_login_tokens(
            user=user,
            subdomain=record.tenant_slug,
            refresh_token_repository=self._refresh_token_repo,
            role_repository=self._role_repo,
            access_token_ttl_seconds=self._access_token_ttl_seconds,
            refresh_token_ttl_seconds=self._refresh_token_ttl_seconds,
            jwt_secret_key=self._jwt_secret_key,
            jwt_algorithm=self._jwt_algorithm,
        )
        return OIDCExchangeResult(
            login_result=login_result,
            onboarding_required=record.onboarding_required,
        )
