from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    String,
    and_,
    cast,
    column,
    func,
    or_,
    select,
    table,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.application.dtos import (
    AuditLogListResponse,
    AuditLogResponse,
)

MAX_EXPORT_ROWS = 10_000

_audit_logs = table(
    "audit_logs",
    column("id"),
    column("created_at"),
    column("tenant_admin_id"),
    column("actor_id"),
    column("actor_email"),
    column("actor_role"),
    column("action"),
    column("resource_type"),
    column("resource_id"),
    column("organisation_unit_id"),
    column("status"),
    column("ip_address"),
    column("user_agent"),
    column("request_id"),
    column("metadata", JSONB),
    column("details", JSONB),
).alias("al")

_users = table(
    "users",
    column("id"),
    column("email"),
    column("role_id"),
).alias("au")

_roles = table(
    "roles",
    column("id"),
    column("name"),
).alias("ar")

_org_units = table(
    "organisation_units",
    column("id"),
    column("parent_id"),
    column("name"),
)


def _as_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    return value if isinstance(value, UUID) else UUID(str(value))


async def _get_accessible_org_unit_ids(
    db: AsyncSession, role_name: str, user_org_unit_id: UUID | None
) -> set[UUID] | None:
    """Return None for admin (tenant-wide), set() if unassigned, or subtree IDs."""
    if role_name == "admin":
        return None
    if user_org_unit_id is None:
        return set()

    ou_child = _org_units.alias("ou_child")
    org_tree = (
        select(_org_units.c.id)
        .where(_org_units.c.id == user_org_unit_id)
        .cte(name="org_tree", recursive=True)
    )
    org_tree = org_tree.union_all(
        select(ou_child.c.id).join(org_tree, ou_child.c.parent_id == org_tree.c.id)
    )
    result = await db.execute(select(org_tree.c.id))
    return {
        row[0] if isinstance(row[0], UUID) else UUID(str(row[0]))
        for row in result.all()
    }


def _row_to_response(row: Any) -> AuditLogResponse:
    raw_details = row.details if row.details is not None else {}
    return AuditLogResponse(
        id=row.id if isinstance(row.id, UUID) else UUID(str(row.id)),
        created_at=row.created_at,
        actor_id=_as_uuid(row.actor_id),
        actor_email=str(row.actor_email) if row.actor_email is not None else None,
        actor_role=str(row.actor_role) if row.actor_role is not None else None,
        action=str(row.action),
        resource_type=str(row.resource_type),
        resource_id=_as_uuid(row.resource_id),
        organisation_unit_id=_as_uuid(row.organisation_unit_id),
        organisation_unit_name=str(row.organisation_unit_name)
        if row.organisation_unit_name is not None
        else None,
        status=str(row.status),
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        user_agent=str(row.user_agent) if row.user_agent is not None else None,
        request_id=str(row.request_id) if row.request_id is not None else None,
        details=dict(raw_details) if isinstance(raw_details, dict) else {},
    )


def _base_select_stmt() -> Any:
    ou = _org_units.alias("ou")
    actor_id_expr = func.coalesce(_audit_logs.c.actor_id, _audit_logs.c.tenant_admin_id)
    return select(
        _audit_logs.c.id,
        _audit_logs.c.created_at,
        actor_id_expr.label("actor_id"),
        func.coalesce(_audit_logs.c.actor_email, cast(_users.c.email, String)).label(
            "actor_email"
        ),
        func.coalesce(_audit_logs.c.actor_role, cast(_roles.c.name, String)).label(
            "actor_role"
        ),
        _audit_logs.c.action,
        _audit_logs.c.resource_type,
        _audit_logs.c.resource_id,
        _audit_logs.c.organisation_unit_id,
        ou.c.name.label("organisation_unit_name"),
        _audit_logs.c.status,
        _audit_logs.c.ip_address,
        _audit_logs.c.user_agent,
        _audit_logs.c.request_id,
        func.coalesce(
            _audit_logs.c.details,
            _audit_logs.c.metadata,
            cast("{}", JSONB),
        ).label("details"),
    ).select_from(
        _audit_logs.outerjoin(_users, _users.c.id == actor_id_expr)
        .outerjoin(_roles, _roles.c.id == _users.c.role_id)
        .outerjoin(ou, ou.c.id == _audit_logs.c.organisation_unit_id)
    )


class SqlAlchemyAuditLogRepository:
    """Read-only tenant-scoped repository for audit logs using SQLAlchemy Core."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _build_conditions(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: UUID | None = None,
        actor_id: UUID | None = None,
        organisation_unit_id: UUID | None = None,
        status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        search: str | None = None,
    ) -> tuple[list[ColumnElement[bool]], bool]:
        """Return (conditions, force_empty)."""
        allowed_ids = await _get_accessible_org_unit_ids(
            self._db, role_name, user_org_unit_id
        )
        conditions: list[ColumnElement[bool]] = []

        if organisation_unit_id is not None:
            if allowed_ids is not None and organisation_unit_id not in allowed_ids:
                raise PermissionError(
                    "You do not have access to audit logs for this organisation unit."
                )
            conditions.append(
                _audit_logs.c.organisation_unit_id == organisation_unit_id
            )
        elif allowed_ids is not None:
            if not allowed_ids:
                return [], True
            conditions.append(_audit_logs.c.organisation_unit_id.in_(allowed_ids))

        if action:
            cleaned = action.strip()
            if cleaned.endswith("."):
                conditions.append(_audit_logs.c.action.like(f"{cleaned}%"))
            else:
                conditions.append(_audit_logs.c.action == cleaned)

        if resource_type:
            conditions.append(_audit_logs.c.resource_type == resource_type.strip())

        if resource_id is not None:
            conditions.append(_audit_logs.c.resource_id == resource_id)

        if actor_id is not None:
            conditions.append(_audit_logs.c.actor_id == actor_id)

        if status is not None:
            conditions.append(_audit_logs.c.status == status)

        if date_from is not None:
            conditions.append(_audit_logs.c.created_at >= date_from)

        if date_to is not None:
            conditions.append(_audit_logs.c.created_at <= date_to)

        if search and search.strip():
            pattern = f"%{search.strip()}%"
            conditions.append(
                or_(
                    _audit_logs.c.actor_email.ilike(pattern),
                    _audit_logs.c.action.ilike(pattern),
                    _audit_logs.c.resource_type.ilike(pattern),
                    _audit_logs.c.request_id.ilike(pattern),
                )
            )

        return conditions, False

    async def list_logs(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: UUID | None = None,
        actor_id: UUID | None = None,
        organisation_unit_id: UUID | None = None,
        status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> AuditLogListResponse:
        conditions, force_empty = await self._build_conditions(
            role_name=role_name,
            user_org_unit_id=user_org_unit_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_id=actor_id,
            organisation_unit_id=organisation_unit_id,
            status=status,
            date_from=date_from,
            date_to=date_to,
            search=search,
        )
        if force_empty:
            return AuditLogListResponse(
                items=[], total=0, page=page, page_size=page_size
            )

        count_stmt = select(func.count()).select_from(_audit_logs)
        if conditions:
            count_stmt = count_stmt.where(and_(*conditions))
        total = int((await self._db.execute(count_stmt)).scalar_one())

        offset = (page - 1) * page_size
        query_stmt = _base_select_stmt()
        if conditions:
            query_stmt = query_stmt.where(and_(*conditions))
        query_stmt = (
            query_stmt.order_by(
                _audit_logs.c.created_at.desc(), _audit_logs.c.id.desc()
            )
            .limit(page_size)
            .offset(offset)
        )
        rows = (await self._db.execute(query_stmt)).all()

        return AuditLogListResponse(
            items=[_row_to_response(r) for r in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def get_log(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        log_id: UUID,
    ) -> AuditLogResponse:
        stmt = _base_select_stmt().where(_audit_logs.c.id == log_id)
        row = (await self._db.execute(stmt)).first()
        if row is None:
            raise LookupError("Audit log entry not found.")

        allowed_ids = await _get_accessible_org_unit_ids(
            self._db, role_name, user_org_unit_id
        )
        if allowed_ids is not None:
            row_ou = _as_uuid(row.organisation_unit_id)
            if row_ou is None or row_ou not in allowed_ids:
                raise PermissionError("You do not have access to this audit log entry.")

        return _row_to_response(row)

    async def fetch_export_logs(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: UUID | None = None,
        actor_id: UUID | None = None,
        organisation_unit_id: UUID | None = None,
        status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        search: str | None = None,
        max_rows: int = MAX_EXPORT_ROWS,
    ) -> tuple[list[AuditLogResponse], bool]:
        """Return (rows, truncated) up to max_rows."""
        conditions, force_empty = await self._build_conditions(
            role_name=role_name,
            user_org_unit_id=user_org_unit_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_id=actor_id,
            organisation_unit_id=organisation_unit_id,
            status=status,
            date_from=date_from,
            date_to=date_to,
            search=search,
        )
        if force_empty:
            return [], False

        query_stmt = _base_select_stmt()
        if conditions:
            query_stmt = query_stmt.where(and_(*conditions))
        query_stmt = query_stmt.order_by(
            _audit_logs.c.created_at.desc(), _audit_logs.c.id.desc()
        ).limit(max_rows + 1)

        rows = (await self._db.execute(query_stmt)).all()
        truncated = len(rows) > max_rows
        return [_row_to_response(r) for r in rows[:max_rows]], truncated
