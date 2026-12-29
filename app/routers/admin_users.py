from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import String, and_, cast, column, func, or_, select, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.composition.audit import record_audit_event
from app.composition.identity import (
    TenantContext,
    get_accessible_org_unit_ids,
    get_tenant_context,
    require_permission,
)
from app.core.security import hash_password
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.interface.schemas.admin_users import (
    AdminUserCreateRequest,
    AdminUserItem,
    AdminUserListResponse,
    UserRoleUpdateRequest,
)
from app.modules.identity.permissions import Permission

router = APIRouter(
    prefix="/admin/users",
    tags=["Admin Users & Role Assignments"],
)

_users_tbl = table(
    "users",
    column("id"),
    column("email"),
    column("name"),
    column("status"),
    column("onboarding_required"),
    column("created_at"),
    column("role_id"),
    column("organisation_unit_id"),
).alias("u")
_roles_tbl = table("roles", column("id"), column("name")).alias("r")
_ou_tbl = table(
    "organisation_units", column("id"), column("name"), column("path")
).alias("ou")


def _hydrated_users_stmt() -> Any:
    return select(
        _users_tbl.c.id,
        cast(_users_tbl.c.email, String).label("email"),
        _users_tbl.c.name,
        cast(_users_tbl.c.status, String).label("status"),
        _users_tbl.c.onboarding_required,
        _users_tbl.c.created_at,
        _users_tbl.c.role_id,
        cast(_roles_tbl.c.name, String).label("role_name"),
        _users_tbl.c.organisation_unit_id,
        _ou_tbl.c.name.label("organisation_unit_name"),
        cast(_ou_tbl.c.path, String).label("organisation_unit_path"),
    ).select_from(
        _users_tbl.outerjoin(
            _roles_tbl, _roles_tbl.c.id == _users_tbl.c.role_id
        ).outerjoin(_ou_tbl, _ou_tbl.c.id == _users_tbl.c.organisation_unit_id)
    )


def _as_uuid(val: Any) -> UUID:
    return val if isinstance(val, UUID) else UUID(str(val))


def _row_to_user_item(row: Any) -> AdminUserItem:
    return AdminUserItem(
        id=_as_uuid(row.id),
        email=str(row.email),
        full_name=str(row.name),
        is_active=str(row.status) == "active",
        status=str(row.status),
        onboarding_required=bool(row.onboarding_required),
        created_at=row.created_at,
        role_id=_as_uuid(row.role_id) if row.role_id else None,
        role_name=str(row.role_name) if row.role_name is not None else None,
        organisation_unit_id=(
            _as_uuid(row.organisation_unit_id) if row.organisation_unit_id else None
        ),
        organisation_unit_name=row.organisation_unit_name,
        organisation_unit_path=row.organisation_unit_path,
    )


async def _assert_org_unit_in_scope(
    session: AsyncSession,
    current_user: CurrentUserContext,
    target_org_unit_id: UUID,
) -> set[UUID] | None:
    allowed_ids = await get_accessible_org_unit_ids(
        session, current_user.role_name, current_user.organisation_unit_id
    )
    if allowed_ids is not None and target_org_unit_id not in allowed_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission on this organisation unit.",
        )
    return allowed_ids


async def _assert_references_exist(
    session: AsyncSession,
    *,
    role_id: UUID,
    org_unit_id: UUID | None = None,
) -> None:
    role_exists = (
        await session.execute(
            text("SELECT 1 FROM roles WHERE id = :id"),
            {"id": role_id},
        )
    ).first()
    if role_exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Role '{role_id}' was not found.",
        )

    if org_unit_id is not None:
        org_exists = (
            await session.execute(
                text("SELECT 1 FROM organisation_units WHERE id = :id"),
                {"id": org_unit_id},
            )
        ).first()
        if org_exists is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Organisation unit '{org_unit_id}' was not found.",
            )


async def _assert_no_privilege_escalation(
    session: AsyncSession,
    current_user: CurrentUserContext,
    target_role_id: UUID,
) -> None:
    if current_user.role_name == "admin":
        return
    rows = (
        await session.execute(
            text(
                "SELECT permission_code FROM role_permissions WHERE role_id = :role_id"
            ),
            {"role_id": target_role_id},
        )
    ).all()
    role_perms = {str(r[0]) for r in rows}
    if not role_perms.issubset(set(current_user.permissions)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot assign a role whose permissions exceed your own.",
        )


async def _assert_not_last_admin(
    session: AsyncSession,
    *,
    target_user_id: UUID,
    old_role_id: UUID | None,
    new_role_id: UUID,
) -> None:
    if old_role_id is None or old_role_id == new_role_id:
        return

    role_row = (
        await session.execute(
            text("SELECT name::text FROM roles WHERE id = :id"),
            {"id": old_role_id},
        )
    ).first()
    if role_row is None or str(role_row[0]) != "admin":
        return

    remaining = int(
        (
            await session.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM users u
                    JOIN roles r ON r.id = u.role_id
                    WHERE r.name = 'admin'
                      AND u.status = 'active'
                      AND u.id <> :user_id
                    """
                ),
                {"user_id": target_user_id},
            )
        ).scalar_one()
        or 0
    )
    if remaining == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot downgrade the last tenant administrator.",
        )


@router.get(
    "",
    response_model=AdminUserListResponse,
    summary="Search Tenant Users",
)
async def list_tenant_users(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.USER_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    search: Annotated[str | None, Query()] = None,
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    role_id: Annotated[UUID | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AdminUserListResponse:
    allowed_ids = await get_accessible_org_unit_ids(
        ctx.session, current_user.role_name, current_user.organisation_unit_id
    )
    if (
        organisation_unit_id is not None
        and allowed_ids is not None
        and organisation_unit_id not in allowed_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this organisation unit.",
        )

    if allowed_ids is not None and len(allowed_ids) == 0:
        return AdminUserListResponse(items=[], total=0, page=page, page_size=page_size)

    conditions: list[Any] = []
    if search is not None and search.strip():
        pattern = f"%{search.strip()}%"
        conditions.append(
            or_(
                cast(_users_tbl.c.email, String).ilike(pattern),
                _users_tbl.c.name.ilike(pattern),
            )
        )
    if allowed_ids is not None:
        conditions.append(_users_tbl.c.organisation_unit_id.in_(allowed_ids))
    if organisation_unit_id is not None:
        conditions.append(_users_tbl.c.organisation_unit_id == organisation_unit_id)
    if role_id is not None:
        conditions.append(_users_tbl.c.role_id == role_id)

    count_stmt = select(func.count()).select_from(_users_tbl)
    if conditions:
        count_stmt = count_stmt.where(and_(*conditions))
    total = int((await ctx.session.execute(count_stmt)).scalar_one() or 0)

    list_stmt = _hydrated_users_stmt()
    if conditions:
        list_stmt = list_stmt.where(and_(*conditions))
    list_stmt = (
        list_stmt.order_by(_users_tbl.c.created_at.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    rows = (await ctx.session.execute(list_stmt)).all()

    return AdminUserListResponse(
        items=[_row_to_user_item(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=AdminUserItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create Tenant User",
)
async def create_tenant_user(
    payload: AdminUserCreateRequest,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.USER_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> AdminUserItem:
    await _assert_references_exist(
        ctx.session,
        role_id=payload.role_id,
        org_unit_id=payload.organisation_unit_id,
    )
    await _assert_org_unit_in_scope(
        ctx.session, current_user, payload.organisation_unit_id
    )
    await _assert_no_privilege_escalation(ctx.session, current_user, payload.role_id)

    if payload.password is None:
        sso_exists = (
            await ctx.session.execute(
                text(
                    "SELECT 1 FROM identity_providers "
                    "WHERE type <> 'standalone' AND is_active = true "
                    "LIMIT 1"
                )
            )
        ).first()
        if sso_exists is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Password is required when no active SSO identity provider "
                    "is configured for this tenant."
                ),
            )

    normalized_email = str(payload.email).strip().lower()
    dup = (
        await ctx.session.execute(
            text("SELECT 1 FROM users WHERE LOWER(email::text) = :email LIMIT 1"),
            {"email": normalized_email},
        )
    ).first()
    if dup is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A user with email '{normalized_email}' already exists.",
        )

    new_user_id = uuid4()
    try:
        await ctx.session.execute(
            text(
                """
                INSERT INTO users (
                    id, organisation_unit_id, role_id, name, email,
                    status, onboarding_required
                )
                VALUES (
                    :id, :org_unit_id, :role_id, :name, :email,
                    'active', false
                )
                """
            ),
            {
                "id": new_user_id,
                "org_unit_id": payload.organisation_unit_id,
                "role_id": payload.role_id,
                "name": payload.name,
                "email": normalized_email,
            },
        )

        if payload.password is not None:
            await ctx.session.execute(
                text(
                    """
                    INSERT INTO identity_providers (
                        id, name, type, auto_login_enabled, is_active
                    )
                    VALUES (
                        :id, 'Local Authentication', 'standalone', false, true
                    )
                    ON CONFLICT (name) DO NOTHING
                    """
                ),
                {"id": uuid4()},
            )
            idp_id = (
                await ctx.session.execute(
                    text(
                        "SELECT id FROM identity_providers "
                        "WHERE name = 'Local Authentication'"
                    )
                )
            ).scalar_one()
            await ctx.session.execute(
                text(
                    """
                    INSERT INTO user_identities (
                        id, user_id, identity_provider_id,
                        provider_user_id, password_hash
                    )
                    VALUES (
                        :id, :user_id, :idp_id, :provider_user_id, :password_hash
                    )
                    """
                ),
                {
                    "id": uuid4(),
                    "user_id": new_user_id,
                    "idp_id": idp_id,
                    "provider_user_id": normalized_email,
                    "password_hash": hash_password(payload.password),
                },
            )

        await record_audit_event(
            ctx.session,
            request=request,
            actor=current_user,
            action="user.created",
            resource_type="user",
            resource_id=new_user_id,
            organisation_unit_id=payload.organisation_unit_id,
            status="success",
            details={
                "email": normalized_email,
                "role_id": str(payload.role_id),
                "organisation_unit_id": str(payload.organisation_unit_id),
                "auth_method": "password"
                if payload.password is not None
                else "sso_only",
            },
            commit=False,
        )
        await ctx.session.commit()
    except IntegrityError as exc:
        await ctx.session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A user with email '{normalized_email}' already exists.",
        ) from exc

    hydrated = (
        await ctx.session.execute(
            _hydrated_users_stmt().where(_users_tbl.c.id == new_user_id)
        )
    ).one()
    return _row_to_user_item(hydrated)


@router.patch(
    "/{user_id}/role",
    response_model=AdminUserItem,
    summary="Update User Role & Organisation Unit",
)
async def update_user_role(
    user_id: UUID,
    payload: UserRoleUpdateRequest,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ROLE_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> AdminUserItem:
    existing = (
        await ctx.session.execute(
            text(
                "SELECT id, role_id, organisation_unit_id, onboarding_required "
                "FROM users WHERE id = :id"
            ),
            {"id": user_id},
        )
    ).first()
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User '{user_id}' was not found.",
        )

    old_role_id = _as_uuid(existing.role_id) if existing.role_id else None
    old_org_id = (
        _as_uuid(existing.organisation_unit_id)
        if existing.organisation_unit_id
        else None
    )
    target_org_id = (
        payload.organisation_unit_id
        if payload.organisation_unit_id is not None
        else old_org_id
    )

    if old_org_id is not None:
        await _assert_org_unit_in_scope(ctx.session, current_user, old_org_id)
    if target_org_id is not None and target_org_id != old_org_id:
        await _assert_org_unit_in_scope(ctx.session, current_user, target_org_id)

    await _assert_references_exist(
        ctx.session,
        role_id=payload.role_id,
        org_unit_id=payload.organisation_unit_id,
    )
    await _assert_no_privilege_escalation(ctx.session, current_user, payload.role_id)
    await _assert_not_last_admin(
        ctx.session,
        target_user_id=user_id,
        old_role_id=old_role_id,
        new_role_id=payload.role_id,
    )

    onboarding_required = (
        False if target_org_id is not None else bool(existing.onboarding_required)
    )
    await ctx.session.execute(
        text(
            """
            UPDATE users
            SET role_id = :role_id,
                organisation_unit_id = :org_unit_id,
                onboarding_required = :onboarding_required,
                updated_at = now()
            WHERE id = :user_id
            """
        ),
        {
            "user_id": user_id,
            "role_id": payload.role_id,
            "org_unit_id": target_org_id,
            "onboarding_required": onboarding_required,
        },
    )
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="user.role_updated",
        resource_type="user",
        resource_id=user_id,
        organisation_unit_id=target_org_id,
        status="success",
        details={
            "target_user_id": str(user_id),
            "old_role_id": str(old_role_id) if old_role_id else None,
            "new_role_id": str(payload.role_id),
            "organisation_unit_id": str(target_org_id) if target_org_id else None,
        },
        commit=False,
    )
    await ctx.session.commit()

    hydrated = (
        await ctx.session.execute(
            _hydrated_users_stmt().where(_users_tbl.c.id == user_id)
        )
    ).one()
    return _row_to_user_item(hydrated)
