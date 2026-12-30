from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import String, and_, cast, column, select, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.composition.audit import record_audit_event
from app.composition.identity import (
    TenantContext,
    get_tenant_context,
    require_permission,
)
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.interface.schemas.group_mappings import (
    GroupMappingCreate,
    GroupMappingResponse,
    GroupMappingUpdate,
)
from app.modules.identity.permissions import Permission

router = APIRouter(
    prefix="/admin/group-mappings",
    tags=["Admin SSO Group Mappings"],
)

_gm = table(
    "group_mappings",
    column("id"),
    column("identity_provider_id"),
    column("external_group_key"),
    column("organisation_unit_id"),
    column("role_id"),
    column("priority"),
    column("created_at"),
).alias("gm")
_idp = table("identity_providers", column("id"), column("name")).alias("idp")
_ou = table("organisation_units", column("id"), column("name"), column("path")).alias(
    "ou"
)
_roles = table("roles", column("id"), column("name")).alias("r")


def _hydrated_mappings_stmt() -> Any:
    return select(
        _gm.c.id,
        _gm.c.identity_provider_id,
        _idp.c.name.label("provider_name"),
        _gm.c.external_group_key,
        _gm.c.organisation_unit_id,
        _ou.c.name.label("organisation_unit_name"),
        cast(_ou.c.path, String).label("organisation_unit_path"),
        _gm.c.role_id,
        _roles.c.name.label("role_name"),
        _gm.c.priority,
        _gm.c.created_at,
    ).select_from(
        _gm.outerjoin(_idp, _idp.c.id == _gm.c.identity_provider_id)
        .outerjoin(_ou, _ou.c.id == _gm.c.organisation_unit_id)
        .outerjoin(_roles, _roles.c.id == _gm.c.role_id)
    )


def _row_to_response(row: Any) -> GroupMappingResponse:
    return GroupMappingResponse(
        id=row.id,
        identity_provider_id=row.identity_provider_id,
        provider_name=row.provider_name,
        external_group_key=row.external_group_key,
        organisation_unit_id=row.organisation_unit_id,
        organisation_unit_name=row.organisation_unit_name,
        organisation_unit_path=row.organisation_unit_path,
        role_id=row.role_id,
        role_name=row.role_name,
        priority=int(row.priority),
        created_at=row.created_at,
    )


async def _validate_references(
    session: AsyncSession,
    *,
    identity_provider_id: UUID | None = None,
    organisation_unit_id: UUID | None = None,
    role_id: UUID | None = None,
) -> None:
    if identity_provider_id is not None:
        exists = (
            await session.execute(
                text("SELECT 1 FROM identity_providers WHERE id = :id"),
                {"id": identity_provider_id},
            )
        ).first()
        if exists is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Identity provider '{identity_provider_id}' was not found.",
            )

    if organisation_unit_id is not None:
        exists = (
            await session.execute(
                text("SELECT 1 FROM organisation_units WHERE id = :id"),
                {"id": organisation_unit_id},
            )
        ).first()
        if exists is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Organisation unit '{organisation_unit_id}' was not found.",
            )

    if role_id is not None:
        exists = (
            await session.execute(
                text("SELECT 1 FROM roles WHERE id = :id"),
                {"id": role_id},
            )
        ).first()
        if exists is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Role '{role_id}' was not found.",
            )


async def _ensure_no_duplicate(
    session: AsyncSession,
    *,
    identity_provider_id: UUID,
    external_group_key: str,
    exclude_id: UUID | None = None,
) -> None:
    dup = (
        await session.execute(
            text(
                """
                SELECT id FROM group_mappings
                WHERE identity_provider_id = :idp_id
                  AND LOWER(btrim(external_group_key)) = LOWER(btrim(:group_key))
                  AND (CAST(:exclude_id AS uuid) IS NULL OR id <> CAST(:exclude_id AS uuid))
                LIMIT 1
                """
            ),
            {
                "idp_id": identity_provider_id,
                "group_key": external_group_key,
                "exclude_id": exclude_id,
            },
        )
    ).first()
    if dup is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Group mapping for '{external_group_key}' already exists on this "
                "identity provider."
            ),
        )


async def _fetch_hydrated_mapping(
    session: AsyncSession, mapping_id: UUID
) -> GroupMappingResponse:
    row = (
        await session.execute(_hydrated_mappings_stmt().where(_gm.c.id == mapping_id))
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Group mapping '{mapping_id}' was not found.",
        )
    return _row_to_response(row)


@router.get(
    "",
    response_model=list[GroupMappingResponse],
    summary="List SSO Group Mappings",
)
async def list_group_mappings(
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    identity_provider_id: Annotated[UUID | None, Query()] = None,
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    role_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
) -> list[GroupMappingResponse]:
    conditions: list[Any] = []
    if identity_provider_id is not None:
        conditions.append(_gm.c.identity_provider_id == identity_provider_id)
    if organisation_unit_id is not None:
        conditions.append(_gm.c.organisation_unit_id == organisation_unit_id)
    if role_id is not None:
        conditions.append(_gm.c.role_id == role_id)
    if search is not None and search.strip():
        conditions.append(_gm.c.external_group_key.ilike(f"%{search.strip()}%"))

    stmt = _hydrated_mappings_stmt()
    if conditions:
        stmt = stmt.where(and_(*conditions))
    stmt = stmt.order_by(_gm.c.priority.asc(), _gm.c.created_at.asc())
    rows = (await ctx.session.execute(stmt)).all()
    return [_row_to_response(r) for r in rows]


@router.post(
    "",
    response_model=GroupMappingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create SSO Group Mapping",
)
async def create_group_mapping(
    payload: GroupMappingCreate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> GroupMappingResponse:
    await _validate_references(
        ctx.session,
        identity_provider_id=payload.identity_provider_id,
        organisation_unit_id=payload.organisation_unit_id,
        role_id=payload.role_id,
    )
    await _ensure_no_duplicate(
        ctx.session,
        identity_provider_id=payload.identity_provider_id,
        external_group_key=payload.external_group_key,
    )

    try:
        inserted = (
            await ctx.session.execute(
                text(
                    """
                    INSERT INTO group_mappings (
                        identity_provider_id, external_group_key,
                        organisation_unit_id, role_id, priority
                    )
                    VALUES (
                        :idp_id, :group_key, :org_unit_id, :role_id, :priority
                    )
                    RETURNING id
                    """
                ),
                {
                    "idp_id": payload.identity_provider_id,
                    "group_key": payload.external_group_key,
                    "org_unit_id": payload.organisation_unit_id,
                    "role_id": payload.role_id,
                    "priority": payload.priority,
                },
            )
        ).first()
        assert inserted is not None
        mapping_id = (
            inserted.id if isinstance(inserted.id, UUID) else UUID(str(inserted.id))
        )
        await record_audit_event(
            ctx.session,
            request=request,
            actor=current_user,
            action="group_mapping.created",
            resource_type="group_mapping",
            resource_id=mapping_id,
            organisation_unit_id=payload.organisation_unit_id,
            status="success",
            details={
                "external_group_key": payload.external_group_key,
                "role_id": str(payload.role_id),
                "organisation_unit_id": str(payload.organisation_unit_id),
                "priority": payload.priority,
            },
            commit=False,
        )
        await ctx.session.commit()
    except IntegrityError as exc:
        await ctx.session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Group mapping for '{payload.external_group_key}' already exists "
                "on this identity provider."
            ),
        ) from exc

    return await _fetch_hydrated_mapping(ctx.session, mapping_id)


@router.patch(
    "/{mapping_id}",
    response_model=GroupMappingResponse,
    summary="Update SSO Group Mapping",
)
async def update_group_mapping(
    mapping_id: UUID,
    payload: GroupMappingUpdate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> GroupMappingResponse:
    existing = (
        await ctx.session.execute(
            text(
                """
                SELECT id, identity_provider_id, external_group_key,
                       organisation_unit_id, role_id, priority
                FROM group_mappings
                WHERE id = :id
                """
            ),
            {"id": mapping_id},
        )
    ).first()
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Group mapping '{mapping_id}' was not found.",
        )

    fields_set = payload.model_fields_set
    new_idp_id = (
        payload.identity_provider_id
        if "identity_provider_id" in fields_set
        and payload.identity_provider_id is not None
        else existing.identity_provider_id
    )
    new_group_key = (
        payload.external_group_key
        if "external_group_key" in fields_set and payload.external_group_key is not None
        else existing.external_group_key
    )
    new_org_unit_id = (
        payload.organisation_unit_id
        if "organisation_unit_id" in fields_set
        else existing.organisation_unit_id
    )
    new_role_id = payload.role_id if "role_id" in fields_set else existing.role_id
    new_priority = (
        payload.priority
        if "priority" in fields_set and payload.priority is not None
        else existing.priority
    )

    if new_org_unit_id is None and new_role_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one of organisation_unit_id or role_id must be set.",
        )

    await _validate_references(
        ctx.session,
        identity_provider_id=new_idp_id
        if "identity_provider_id" in fields_set
        else None,
        organisation_unit_id=new_org_unit_id
        if "organisation_unit_id" in fields_set
        else None,
        role_id=new_role_id if "role_id" in fields_set else None,
    )
    await _ensure_no_duplicate(
        ctx.session,
        identity_provider_id=new_idp_id,
        external_group_key=new_group_key,
        exclude_id=mapping_id,
    )

    try:
        await ctx.session.execute(
            text(
                """
                UPDATE group_mappings
                SET identity_provider_id = :idp_id,
                    external_group_key = :group_key,
                    organisation_unit_id = :org_unit_id,
                    role_id = :role_id,
                    priority = :priority
                WHERE id = :id
                """
            ),
            {
                "id": mapping_id,
                "idp_id": new_idp_id,
                "group_key": new_group_key,
                "org_unit_id": new_org_unit_id,
                "role_id": new_role_id,
                "priority": new_priority,
            },
        )
        await record_audit_event(
            ctx.session,
            request=request,
            actor=current_user,
            action="group_mapping.updated",
            resource_type="group_mapping",
            resource_id=mapping_id,
            organisation_unit_id=new_org_unit_id,
            status="success",
            details={
                "external_group_key": new_group_key,
                "old_role_id": str(existing.role_id) if existing.role_id else None,
                "new_role_id": str(new_role_id) if new_role_id else None,
                "old_organisation_unit_id": (
                    str(existing.organisation_unit_id)
                    if existing.organisation_unit_id
                    else None
                ),
                "new_organisation_unit_id": (
                    str(new_org_unit_id) if new_org_unit_id else None
                ),
                "priority": new_priority,
            },
            commit=False,
        )
        await ctx.session.commit()
    except IntegrityError as exc:
        await ctx.session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Group mapping for '{new_group_key}' already exists on this "
                "identity provider."
            ),
        ) from exc

    return await _fetch_hydrated_mapping(ctx.session, mapping_id)


@router.delete(
    "/{mapping_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete SSO Group Mapping",
)
async def delete_group_mapping(
    mapping_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.IDP_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> Response:
    deleted = (
        await ctx.session.execute(
            text(
                "DELETE FROM group_mappings WHERE id = :id "
                "RETURNING id, external_group_key, organisation_unit_id, role_id"
            ),
            {"id": mapping_id},
        )
    ).first()
    if deleted is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Group mapping '{mapping_id}' was not found.",
        )
    deleted_ou = (
        deleted.organisation_unit_id
        if isinstance(deleted.organisation_unit_id, UUID)
        else UUID(str(deleted.organisation_unit_id))
        if deleted.organisation_unit_id is not None
        else None
    )
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="group_mapping.deleted",
        resource_type="group_mapping",
        resource_id=mapping_id,
        organisation_unit_id=deleted_ou,
        status="success",
        details={
            "external_group_key": str(deleted.external_group_key),
            "role_id": str(deleted.role_id) if deleted.role_id else None,
        },
        commit=False,
    )
    await ctx.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
