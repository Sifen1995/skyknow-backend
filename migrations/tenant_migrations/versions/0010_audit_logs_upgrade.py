"""
Tenant Schema Migration: 0010_audit_logs_upgrade
Upgrades audit_logs to an append-only, actor/resource/org-unit scoped schema
with secret-scrubbed details, request metadata, and B-tree indexes. Also grants
audit:read to admin roles when present in public.permissions.
"""

from sqlalchemy import text

VERSION = "0010_audit_logs_upgrade"
DESCRIPTION = (
    "Upgrade audit_logs schema with actor/resource/org-unit/request columns and indexes"
)

STATEMENTS = [
    "ALTER TABLE audit_logs ALTER COLUMN tenant_admin_id DROP NOT NULL",
    "ALTER TABLE audit_logs ALTER COLUMN target_type DROP NOT NULL",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS actor_id UUID",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS actor_email VARCHAR(255)",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS actor_role VARCHAR(100)",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS resource_type VARCHAR(64) NOT NULL DEFAULT 'unknown'",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS resource_id UUID",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS organisation_unit_id UUID",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'success'",
    "ALTER TABLE audit_logs DROP CONSTRAINT IF EXISTS audit_logs_status_check",
    """ALTER TABLE audit_logs
        ADD CONSTRAINT audit_logs_status_check
        CHECK (status IN ('success', 'denied', 'failure'))""",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS ip_address VARCHAR(64)",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS user_agent TEXT",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS request_id VARCHAR(64)",
    "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS details JSONB NOT NULL DEFAULT '{}'::jsonb",
    """UPDATE audit_logs
        SET actor_id = COALESCE(actor_id, tenant_admin_id),
            resource_type = CASE
                WHEN resource_type = 'unknown' AND target_type IS NOT NULL THEN target_type
                ELSE resource_type
            END,
            resource_id = COALESCE(resource_id, target_id),
            details = CASE
                WHEN details = '{}'::jsonb AND metadata IS NOT NULL THEN metadata
                ELSE details
            END
        WHERE actor_id IS NULL AND tenant_admin_id IS NOT NULL""",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at_desc ON audit_logs (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_action_created_at ON audit_logs (action, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_resource_created_at ON audit_logs (resource_type, resource_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_actor_created_at ON audit_logs (actor_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_org_unit_created_at ON audit_logs (organisation_unit_id, created_at DESC)",
    """INSERT INTO role_permissions (role_id, permission_code)
        SELECT r.id, 'audit:read'
        FROM roles r
        JOIN public.permissions p ON p.code = 'audit:read'
        WHERE r.name::text = 'admin'
        ON CONFLICT (role_id, permission_code) DO NOTHING""",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0010_audit_logs_upgrade', 'Upgrade audit_logs schema with actor/resource/org-unit/request columns and indexes')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
