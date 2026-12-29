import logging
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import column, func, insert, select, table
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.application.service import scrub_secrets

logger = logging.getLogger(__name__)

_VALID_SCHEMA_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

_audit_logs_table = table(
    "audit_logs",
    column("tenant_admin_id"),
    column("actor_id"),
    column("actor_email"),
    column("actor_role"),
    column("action"),
    column("target_type"),
    column("target_id"),
    column("resource_type"),
    column("resource_id"),
    column("organisation_unit_id"),
    column("status"),
    column("ip_address"),
    column("user_agent"),
    column("request_id"),
    column("metadata", JSONB),
    column("details", JSONB),
)


def extract_request_metadata(
    request: Request | None,
) -> tuple[str | None, str | None, str | None]:
    """Return (ip_address, user_agent, request_id) from a FastAPI Request."""
    if request is None:
        return None, None, None

    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        ip_address: str | None = forwarded_for.split(",")[0].strip()[:64] or None
    elif request.client is not None:
        ip_address = request.client.host[:64] if request.client.host else None
    else:
        ip_address = None

    user_agent = request.headers.get("user-agent")
    req_id_raw = getattr(request.state, "request_id", None) or request.headers.get(
        "x-request-id"
    )
    request_id = str(req_id_raw)[:64] if req_id_raw else None
    return ip_address, user_agent, request_id


def _extract_actor_fields(
    actor: Any | None,
) -> tuple[UUID | None, str | None, str | None]:
    if actor is None:
        return None, None, None
    actor_id = getattr(actor, "user_id", None) or getattr(actor, "id", None)
    actor_email = getattr(actor, "email", None)
    actor_role = getattr(actor, "role_name", None) or getattr(actor, "role", None)
    return (
        actor_id if isinstance(actor_id, UUID) else None,
        str(actor_email)[:255] if actor_email else None,
        str(actor_role)[:100] if actor_role else None,
    )


async def _insert_audit_row(
    db: AsyncSession,
    *,
    actor_id: UUID | None,
    actor_email: str | None,
    actor_role: str | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None,
    organisation_unit_id: UUID | None,
    status: str,
    ip_address: str | None,
    user_agent: str | None,
    request_id: str | None,
    safe_details: dict[str, Any],
) -> None:
    stmt = insert(_audit_logs_table).values(
        tenant_admin_id=actor_id,
        actor_id=actor_id,
        actor_email=actor_email,
        actor_role=actor_role,
        action=action[:100],
        target_type=resource_type[:100],
        target_id=resource_id,
        resource_type=resource_type[:64],
        resource_id=resource_id,
        organisation_unit_id=organisation_unit_id,
        status=status,
        ip_address=ip_address,
        user_agent=user_agent,
        request_id=request_id,
        metadata=safe_details,
        details=safe_details,
    )
    await db.execute(stmt)


async def record_audit_event(
    db: AsyncSession,
    *,
    action: str,
    resource_type: str,
    request: Request | None = None,
    actor: Any | None = None,
    actor_email: str | None = None,
    actor_role: str | None = None,
    resource_id: UUID | None = None,
    organisation_unit_id: UUID | None = None,
    status: str = "success",
    details: dict[str, Any] | None = None,
    commit: bool = False,
    isolated_session_factory: Callable[[], Any] | None = None,
    tenant_schema: str | None = None,
) -> None:
    """Append a secret-scrubbed audit log entry using parameterized SQLAlchemy Core."""
    derived_id, derived_email, derived_role = _extract_actor_fields(actor)
    final_email = actor_email or derived_email
    final_role = actor_role or derived_role
    ip_address, user_agent, request_id = extract_request_metadata(request)
    raw_scrubbed = scrub_secrets(details or {})
    safe_details = raw_scrubbed if isinstance(raw_scrubbed, dict) else {}

    if isolated_session_factory is not None:
        try:
            async with isolated_session_factory() as iso_db:
                if tenant_schema:
                    if not _VALID_SCHEMA_PATTERN.fullmatch(tenant_schema):
                        raise ValueError("Invalid tenant schema identifier.")
                    await iso_db.execute(
                        select(
                            func.set_config(
                                "search_path", f"{tenant_schema}, public", True
                            )
                        )
                    )
                await _insert_audit_row(
                    iso_db,
                    actor_id=derived_id,
                    actor_email=final_email,
                    actor_role=final_role,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    organisation_unit_id=organisation_unit_id,
                    status=status,
                    ip_address=ip_address,
                    user_agent=user_agent,
                    request_id=request_id,
                    safe_details=safe_details,
                )
                await iso_db.commit()
        except Exception:
            logger.exception("Failed to record isolated audit event %s", action)
        return

    await _insert_audit_row(
        db,
        actor_id=derived_id,
        actor_email=final_email,
        actor_role=final_role,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        organisation_unit_id=organisation_unit_id,
        status=status,
        ip_address=ip_address,
        user_agent=user_agent,
        request_id=request_id,
        safe_details=safe_details,
    )
    if commit:
        await db.commit()
