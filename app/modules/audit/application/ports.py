from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.modules.audit.application.dtos import (
    AuditLogListResponse,
    AuditLogResponse,
)


class AuditLogRepository(Protocol):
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
    ) -> AuditLogListResponse: ...

    async def get_log(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        log_id: UUID,
    ) -> AuditLogResponse: ...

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
        max_rows: int = 10_000,
    ) -> tuple[list[AuditLogResponse], bool]: ...
