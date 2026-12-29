import csv
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.composition.audit import get_audit_repository, record_audit_event
from app.composition.identity import (
    TenantContext,
    get_tenant_context,
    require_permission,
)
from app.modules.audit.application.dtos import (
    AuditLogListResponse,
    AuditLogResponse,
)
from app.modules.audit.application.ports import AuditLogRepository
from app.modules.audit.application.service import escape_csv_cell
from app.modules.audit.interface.schemas import AuditStatus, ExportFormat
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import Permission

router = APIRouter(prefix="/admin/audit-logs", tags=["Admin Audit Logs"])

_CSV_HEADERS = [
    "id",
    "created_at",
    "actor_id",
    "actor_email",
    "actor_role",
    "action",
    "resource_type",
    "resource_id",
    "organisation_unit_id",
    "organisation_unit_name",
    "status",
    "ip_address",
    "user_agent",
    "request_id",
    "details",
]


def _stream_csv(rows: list[AuditLogResponse]) -> Iterator[str]:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_CSV_HEADERS)
    yield buffer.getvalue()
    buffer.seek(0)
    buffer.truncate(0)

    for row in rows:
        writer.writerow(
            [
                escape_csv_cell(row.id),
                escape_csv_cell(row.created_at.isoformat()),
                escape_csv_cell(row.actor_id),
                escape_csv_cell(row.actor_email),
                escape_csv_cell(row.actor_role),
                escape_csv_cell(row.action),
                escape_csv_cell(row.resource_type),
                escape_csv_cell(row.resource_id),
                escape_csv_cell(row.organisation_unit_id),
                escape_csv_cell(row.organisation_unit_name),
                escape_csv_cell(row.status),
                escape_csv_cell(row.ip_address),
                escape_csv_cell(row.user_agent),
                escape_csv_cell(row.request_id),
                escape_csv_cell(json.dumps(row.details, default=str)),
            ]
        )
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)


def _stream_json(rows: list[AuditLogResponse]) -> Iterator[str]:
    yield "["
    for idx, row in enumerate(rows):
        if idx > 0:
            yield ","
        yield json.dumps(row.model_dump(mode="json"), default=str)
    yield "]"


@router.get(
    "",
    response_model=AuditLogListResponse,
    summary="List Tenant Audit Logs",
)
async def list_audit_logs(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.AUDIT_READ))
    ],
    repo: Annotated[AuditLogRepository, Depends(get_audit_repository)],
    action: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    resource_id: Annotated[UUID | None, Query()] = None,
    actor_id: Annotated[UUID | None, Query()] = None,
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    audit_status: Annotated[AuditStatus | None, Query(alias="status")] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AuditLogListResponse:
    try:
        return await repo.list_logs(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_id=actor_id,
            organisation_unit_id=organisation_unit_id,
            status=audit_status,
            date_from=date_from,
            date_to=date_to,
            search=search,
            page=page,
            page_size=page_size,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc


@router.get(
    "/export",
    summary="Export Tenant Audit Logs (CSV / JSON)",
)
async def export_audit_logs(
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.AUDIT_READ))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[AuditLogRepository, Depends(get_audit_repository)],
    export_format: Annotated[ExportFormat, Query(alias="format")] = ExportFormat.CSV,
    action: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    resource_id: Annotated[UUID | None, Query()] = None,
    actor_id: Annotated[UUID | None, Query()] = None,
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    audit_status: Annotated[AuditStatus | None, Query(alias="status")] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
) -> StreamingResponse:
    try:
        rows, truncated = await repo.fetch_export_logs(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            actor_id=actor_id,
            organisation_unit_id=organisation_unit_id,
            status=audit_status,
            date_from=date_from,
            date_to=date_to,
            search=search,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc

    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="audit.exported",
        resource_type="audit_log",
        organisation_unit_id=organisation_unit_id or current_user.organisation_unit_id,
        status="success",
        details={
            "format": export_format,
            "row_count": len(rows),
            "truncated": truncated,
            "filters": {
                "action": action,
                "resource_type": resource_type,
                "resource_id": str(resource_id) if resource_id else None,
                "actor_id": str(actor_id) if actor_id else None,
                "organisation_unit_id": str(organisation_unit_id)
                if organisation_unit_id
                else None,
                "status": audit_status,
                "date_from": date_from.isoformat() if date_from else None,
                "date_to": date_to.isoformat() if date_to else None,
                "search": search,
            },
        },
        commit=True,
    )

    date_str = datetime.now(UTC).strftime("%Y-%m-%d")
    filename = f"audit-logs-{ctx.subdomain}-{date_str}.{export_format}"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Export-Truncated": "true" if truncated else "false",
    }

    if export_format == "json":
        return StreamingResponse(
            _stream_json(rows),
            media_type="application/json",
            headers=headers,
        )
    return StreamingResponse(
        _stream_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


@router.get(
    "/{log_id}",
    response_model=AuditLogResponse,
    summary="Get Single Audit Log Entry",
)
async def get_audit_log(
    log_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.AUDIT_READ))
    ],
    repo: Annotated[AuditLogRepository, Depends(get_audit_repository)],
) -> AuditLogResponse:
    try:
        return await repo.get_log(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            log_id=log_id,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
