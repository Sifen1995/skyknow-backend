from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def upgrade(session: AsyncSession) -> None:
    await session.execute(
        text("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_admin_id UUID NOT NULL,
            action VARCHAR(100) NOT NULL,
            target_type VARCHAR(100) NOT NULL,
            target_id UUID,
            metadata JSONB DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    )

    await session.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_audit_logs_tenant_admin_id ON audit_logs (tenant_admin_id)"
        )
    )
    await session.execute(
        text("CREATE INDEX IF NOT EXISTS ix_audit_logs_action ON audit_logs (action)")
    )
    await session.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at DESC)"
        )
    )
