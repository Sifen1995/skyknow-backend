import logging
import re
from typing import Any

from sqlalchemy import column, delete, table, text

from app.composition.database import session_factory
from app.core.db import set_tenant_search_path

_refresh_tokens = table(
    "refresh_tokens",
    column("revoked_at"),
    column("family_id"),
)

logger = logging.getLogger(__name__)


# Helper: Convert a tenant's subdomain (e.g. "cbe") into its PostgreSQL schema name ("tenant_cbe").
# We strip any unsafe characters so the schema identifier is always safe to interpolate.
def _to_tenant_schema(subdomain: str) -> str:
    clean = re.sub(r"[^a-z0-9]", "_", subdomain.strip().lower()).strip("_")
    return f"tenant_{clean}"


# Arq Job Function:
# Every Arq background task or cron job must be an `async def` whose first argument is `ctx`
# (a dictionary shared across the worker's lifecycle, containing Redis connection info, etc.).
async def cleanup_revoked_refresh_tokens(ctx: dict[str, Any]) -> dict[str, int]:
    """Delete all revoked refresh tokens from super admin and every active tenant schema."""
    super_admin_deleted = 0
    tenant_deleted = 0
    tenants_processed = 0

    # 1. Open an async SQLAlchemy database session using the shared session_factory.
    #    Arq runs jobs outside FastAPI HTTP requests, so we manage the DB session lifecycle here.
    async with session_factory() as db:
        # 2. Delete all revoked refresh tokens for Platform Super Admins (stored in the `public` schema).
        #    `RETURNING family_id` lets us count the exact number of deleted rows portably.
        sa_result = await db.execute(
            text(
                """
                DELETE FROM public.platform_admin_refresh_tokens
                WHERE revoked_at IS NOT NULL
                RETURNING family_id
                """
            )
        )
        super_admin_deleted = len(sa_result.all())

        # 3. Fetch all non-deleted tenants from `public.tenants` so we know which tenant schemas to clean.
        tenant_rows = (
            await db.execute(
                text("SELECT subdomain FROM public.tenants WHERE status != 'deleted'")
            )
        ).all()

        # 4. Iterate over each tenant and delete revoked tokens from its isolated `<tenant_schema>.refresh_tokens`.
        for row in tenant_rows:
            schema_name = _to_tenant_schema(str(row[0]))

            # 4a. Verify the schema actually exists in PostgreSQL before querying it
            #     (protects against partially provisioned or missing schemas).
            schema_exists = (
                await db.execute(
                    text(
                        "SELECT 1 FROM information_schema.schemata WHERE schema_name = :schema"
                    ),
                    {"schema": schema_name},
                )
            ).first()
            if schema_exists is None:
                continue

            # 4b. Wrap each tenant's DELETE in a savepoint (`begin_nested`) so if one tenant schema
            #     errors out, it rolls back only that tenant and continues cleaning the remaining ones.
            try:
                async with db.begin_nested():
                    await set_tenant_search_path(db, schema_name, is_local=True)
                    stmt = (
                        delete(_refresh_tokens)
                        .where(_refresh_tokens.c.revoked_at.is_not(None))
                        .returning(_refresh_tokens.c.family_id)
                    )
                    res = await db.execute(stmt)
                    tenant_deleted += len(res.all())
                    tenants_processed += 1
            except Exception as exc:  # noqa: BLE001 - isolate per-tenant failures
                logger.error(
                    "Failed to clean expired sessions for schema %s (error=%s)",
                    schema_name,
                    type(exc).__name__,
                )

        # 5. Commit all deletions across `public` and tenant schemas in one transaction.
        await db.commit()

    logger.info(
        "Revoked refresh token cleanup complete: super_admin_deleted=%d, tenant_deleted=%d, tenants_processed=%d",
        super_admin_deleted,
        tenant_deleted,
        tenants_processed,
    )
    # 6. Arq records whatever dict you return as the job's result in Redis.
    return {
        "super_admin_deleted": super_admin_deleted,
        "tenant_deleted": tenant_deleted,
        "tenants_processed": tenants_processed,
    }
