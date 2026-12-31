import dataclasses
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from arq.connections import ArqRedis
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.composition.database import get_db
from app.composition.platform_admin import (
    get_platform_admin_login_use_case,
    get_platform_admin_logout_use_case,
    get_platform_admin_refresh_use_case,
)
from app.composition.redis import get_arq_redis
from app.composition.tenants import (
    get_delete_tenant_use_case,
    get_list_tenants_use_case,
    get_provision_tenant_use_case,
    get_upload_tenant_logo_use_case,
)
from app.config import settings
from app.core.db import set_tenant_search_path
from app.modules.platform_admin.application.auth import (
    Login,
    Logout,
    RefreshTokenUseCase,
)
from app.modules.platform_admin.interface.schemas import (
    LogoutRequest,
    RefreshRequest,
    RefreshResponse,
    SuperUserProfileResponse,
    SuperUserRequest,
    SuperUserResponse,
)
from app.modules.tenants.application.branding import UploadTenantLogo
from app.modules.tenants.application.dtos import ProvisionTenantInput
from app.modules.tenants.application.tenants import (
    DeleteTenant,
    ListTenants,
    ProvisionTenant,
)
from app.modules.tenants.interface.schemas import (
    DeleteTenantResponse,
    ProvisionTenantForm,
    ProvisionTenantResponse,
    TenantResponse,
    UploadTenantLogoResponse,
)
from app.routers.security import (
    require_authenticated_platform_admin,
    require_trusted_origin,
)

router = APIRouter(prefix="/platform-admin", tags=["Platform Admin"])


@router.post(
    "/login",
    response_model=SuperUserResponse,
    summary="Platform admin login",
    description=(
        "Authenticates platform administrator credentials and returns an access token, "
        "rotating refresh token, and administrator profile."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        401: {"description": "Invalid email or password."},
        403: {"description": "Untrusted request origin."},
        422: {"description": "Validation error on request body."},
    },
)
async def login(
    request: SuperUserRequest,
    use_case: Annotated[Login, Depends(get_platform_admin_login_use_case)],
) -> SuperUserResponse:
    result = await use_case.execute(request)
    return SuperUserResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        family_id=result.family_id,
        current_generation=result.current_generation,
        token_type="bearer",
        expires_in=result.expires_in,
        admin=SuperUserProfileResponse.model_validate(result.admin),
    )


@router.post(
    "/refresh",
    response_model=RefreshResponse,
    summary="Rotate platform admin refresh token",
    description=(
        "Validates the incoming family_id, generation count, and refresh token secret. "
        "Atomically increments the count, stores the new secret hash in the same row, "
        "and returns a fresh access token and rotated refresh token."
    ),
    dependencies=[Depends(require_trusted_origin)],
    responses={
        401: {"description": "Refresh token is invalid, expired, or compromised."},
        403: {"description": "Untrusted request origin."},
        422: {"description": "Validation error on request body."},
    },
)
async def refresh_token(
    request: RefreshRequest,
    use_case: Annotated[
        RefreshTokenUseCase, Depends(get_platform_admin_refresh_use_case)
    ],
) -> RefreshResponse:
    result = await use_case.execute(request)
    return RefreshResponse(
        access_token=result.access_token,
        refresh_token=result.refresh_token,
        family_id=result.family_id,
        current_generation=result.current_generation,
        token_type="bearer",
        expires_in=result.expires_in,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Platform admin logout",
    description="Revokes the platform admin refresh token family.",
    dependencies=[Depends(require_trusted_origin)],
    responses={
        204: {"description": "Successfully logged out."},
        403: {"description": "Untrusted request origin."},
        422: {"description": "Validation error on request body."},
    },
)
async def logout(
    request: LogoutRequest,
    use_case: Annotated[Logout, Depends(get_platform_admin_logout_use_case)],
) -> Response:
    await use_case.execute(request)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/tenants",
    status_code=status.HTTP_201_CREATED,
    response_model=ProvisionTenantResponse,
    summary="Provision a new tenant",
    description=(
        "Registers a new tenant, dynamically creates its isolated PostgreSQL schema, "
        "executes the tenant schema DDL, seeds initial roles and organization structure, "
        "and creates the initial tenant administrator."
    ),
    dependencies=[
        Depends(require_trusted_origin),
        Depends(require_authenticated_platform_admin),
    ],
    responses={
        201: {"description": "Tenant provisioned successfully."},
        401: {"description": "Authentication required."},
        403: {"description": "Untrusted request origin."},
        409: {"description": "Subdomain or custom domain already exists."},
        422: {"description": "Validation error on request body."},
        500: {"description": "Tenant provisioning failed."},
    },
)
async def provision_tenant(
    form: Annotated[ProvisionTenantForm, Depends()],
    provision_use_case: Annotated[
        ProvisionTenant, Depends(get_provision_tenant_use_case)
    ],
    upload_logo_use_case: Annotated[
        UploadTenantLogo, Depends(get_upload_tenant_logo_use_case)
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
    arq_pool: Annotated[ArqRedis, Depends(get_arq_redis)],
) -> ProvisionTenantResponse:
    result = await provision_use_case.execute(
        ProvisionTenantInput(
            name=form.name,
            subdomain=form.subdomain,
            admin_email=form.admin_email,
            admin_name=form.admin_name,
            temporary_password=form.temporary_password,
            hosting_mode=form.hosting_mode,
            custom_domain=form.custom_domain,
            primary_color=form.primary_color,
            secondary_color=form.secondary_color,
            logo_url=None,
        )
    )

    if not form.temporary_password:
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(
            hours=settings.INVITE_TOKEN_TTL_HOURS
        )
        await set_tenant_search_path(db, result.schema_name, is_local=True)
        await db.execute(
            text(
                """
                INSERT INTO user_invitations (user_id, token_hash, expires_at)
                VALUES (:user_id, :token_hash, :expires_at)
                """
            ),
            {
                "user_id": result.admin_user_id,
                "token_hash": token_hash,
                "expires_at": expires_at,
            },
        )
        await db.commit()
        invite_url = (
            f"{settings.FRONTEND_URL.rstrip('/')}"
            f"/accept-invite?tenant={result.subdomain}#token={raw_token}"
        )
        await arq_pool.enqueue_job(
            "send_invitation_email",
            to_email=result.admin_email,
            to_name=result.admin_name,
            tenant_name=result.name,
            invite_url=invite_url,
            expires_hours=settings.INVITE_TOKEN_TTL_HOURS,
        )

    # If logo file is uploaded directly in Swagger/form, save and update logo_url
    if form.logo is not None and form.logo.filename:
        logo_content = await form.logo.read()
        if logo_content:
            logo_url = await upload_logo_use_case.execute(
                subdomain=form.subdomain,
                file_bytes=logo_content,
                content_type=form.logo.content_type,
                filename=form.logo.filename,
            )
            result = dataclasses.replace(result, logo_url=logo_url)

    return ProvisionTenantResponse.model_validate(result)


@router.get(
    "/tenants",
    response_model=list[TenantResponse],
    summary="List all tenants",
    description=(
        "Returns a list of all provisioned tenants in the platform, "
        "ordered by creation date descending."
    ),
    dependencies=[
        Depends(require_trusted_origin),
        Depends(require_authenticated_platform_admin),
    ],
    responses={
        200: {"description": "List of tenants retrieved successfully."},
        401: {"description": "Authentication required."},
        403: {"description": "Untrusted request origin."},
    },
)
async def list_tenants(
    use_case: Annotated[ListTenants, Depends(get_list_tenants_use_case)],
) -> list[TenantResponse]:
    tenants = await use_case.execute()
    return [TenantResponse.model_validate(t) for t in tenants]


@router.post(
    "/tenants/{subdomain}/logo",
    response_model=UploadTenantLogoResponse,
    summary="Upload tenant brand logo",
    description=(
        "Uploads a brand logo file (PNG, JPEG, SVG, WebP, max 2MB) for the specified tenant. "
        "Saves the asset to the server's asset directory and stores the public URL in the database."
    ),
    dependencies=[
        Depends(require_trusted_origin),
        Depends(require_authenticated_platform_admin),
    ],
    responses={
        200: {"description": "Logo uploaded successfully."},
        400: {"description": "Invalid file format or file size."},
        401: {"description": "Authentication required."},
        403: {"description": "Untrusted request origin."},
        404: {"description": "Tenant was not found."},
        422: {"description": "Invalid file upload or tenant identifier."},
    },
)
async def upload_tenant_logo(
    subdomain: str,
    file: Annotated[UploadFile, File(...)],
    use_case: Annotated[UploadTenantLogo, Depends(get_upload_tenant_logo_use_case)],
) -> UploadTenantLogoResponse:
    content = await file.read()
    logo_url = await use_case.execute(
        subdomain=subdomain,
        file_bytes=content,
        content_type=file.content_type,
        filename=file.filename,
    )
    return UploadTenantLogoResponse(
        subdomain=subdomain,
        logo_url=logo_url,
    )


@router.post(
    "/tenants/{subdomain}/resend-invite",
    summary="Resend Tenant Admin invitation email",
    description=(
        "Revokes any previous unused invitation tokens for the unactivated tenant admin, "
        "issues a new hashed token, and enqueues an invitation email via Arq."
    ),
    dependencies=[
        Depends(require_trusted_origin),
        Depends(require_authenticated_platform_admin),
    ],
    responses={
        200: {"description": "New invitation queued."},
        401: {"description": "Authentication required."},
        404: {"description": "Tenant or pending admin user not found."},
        409: {"description": "Tenant admin is already activated."},
    },
)
async def resend_tenant_invite(
    subdomain: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    arq_pool: Annotated[ArqRedis, Depends(get_arq_redis)],
) -> dict[str, object]:
    clean_subdomain = subdomain.strip().lower()
    tenant_row = (
        await db.execute(
            text("SELECT name, subdomain FROM public.tenants WHERE subdomain = :sub"),
            {"sub": clean_subdomain},
        )
    ).first()
    if tenant_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Tenant '{clean_subdomain}' not found.",
        )

    schema_name = f"tenant_{clean_subdomain.replace('-', '_')}"
    await set_tenant_search_path(db, schema_name, is_local=True)

    admin_row = (
        await db.execute(
            text(
                """
                SELECT u.id, u.name, u.email::text AS email, u.status::text AS status,
                       EXISTS (
                           SELECT 1 FROM user_identities ui
                           JOIN identity_providers idp ON idp.id = ui.identity_provider_id
                           WHERE ui.user_id = u.id
                             AND idp.type = 'standalone'
                             AND ui.password_hash IS NOT NULL
                       ) AS has_password
                FROM users u
                JOIN roles r ON r.id = u.role_id
                WHERE r.name::text = 'admin'
                ORDER BY u.created_at ASC
                LIMIT 1
                """
            )
        )
    ).first()
    if admin_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant admin user not found.",
        )
    if bool(admin_row.has_password) or str(admin_row.status) == "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tenant admin account is already activated.",
        )

    admin_user_id = (
        admin_row.id if isinstance(admin_row.id, UUID) else UUID(str(admin_row.id))
    )
    await db.execute(
        text(
            """
            UPDATE user_invitations
            SET revoked_at = now()
            WHERE user_id = :user_id
              AND used_at IS NULL
              AND revoked_at IS NULL
            """
        ),
        {"user_id": admin_user_id},
    )

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    expires_at = datetime.now(UTC) + timedelta(hours=settings.INVITE_TOKEN_TTL_HOURS)
    await db.execute(
        text(
            """
            INSERT INTO user_invitations (user_id, token_hash, expires_at)
            VALUES (:user_id, :token_hash, :expires_at)
            """
        ),
        {
            "user_id": admin_user_id,
            "token_hash": token_hash,
            "expires_at": expires_at,
        },
    )
    await db.commit()

    invite_url = (
        f"{settings.FRONTEND_URL.rstrip('/')}"
        f"/accept-invite?tenant={clean_subdomain}#token={raw_token}"
    )
    await arq_pool.enqueue_job(
        "send_invitation_email",
        to_email=str(admin_row.email),
        to_name=str(admin_row.name),
        tenant_name=str(tenant_row.name),
        invite_url=invite_url,
        expires_hours=settings.INVITE_TOKEN_TTL_HOURS,
    )
    return {
        "subdomain": clean_subdomain,
        "email": str(admin_row.email),
        "expires_at": expires_at.isoformat(),
        "message": "Invitation email queued.",
    }


@router.delete(
    "/tenants/{subdomain}",
    response_model=DeleteTenantResponse,
    summary="Delete a tenant",
    description=(
        "Completely deletes a tenant from the database (including dropping its dedicated schema "
        "and all associated tables/objects), removes its uploaded brand logo and assets from disk "
        "(served by Nginx), and invalidates all cached tenant entries in Redis."
    ),
    dependencies=[
        Depends(require_trusted_origin),
        Depends(require_authenticated_platform_admin),
    ],
    responses={
        200: {"description": "Tenant and assets deleted successfully."},
        401: {"description": "Authentication required."},
        403: {"description": "Untrusted request origin."},
        404: {"description": "Tenant was not found."},
    },
)
async def delete_tenant(
    subdomain: str,
    use_case: Annotated[DeleteTenant, Depends(get_delete_tenant_use_case)],
) -> DeleteTenantResponse:
    await use_case.execute(subdomain=subdomain)
    return DeleteTenantResponse(
        subdomain=subdomain,
        message=f"Tenant '{subdomain}' and all its assets have been successfully deleted.",
    )
