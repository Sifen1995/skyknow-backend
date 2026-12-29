from typing import Annotated

from fastapi import Depends

from app.composition.identity import TenantContext, get_tenant_context
from app.modules.audit.infrastructure.repository import SqlAlchemyAuditLogRepository
from app.modules.audit.infrastructure.service import record_audit_event


def get_audit_repository(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> SqlAlchemyAuditLogRepository:
    return SqlAlchemyAuditLogRepository(ctx.session)


__all__ = ["get_audit_repository", "record_audit_event"]
