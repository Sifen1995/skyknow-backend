"""
Tenant Schema Migration: 0011_user_invitations
Creates the user_invitations table for single-use hashed invitation tokens
used in the Tenant Admin email invitation and set-password flow.
"""

from sqlalchemy import text

VERSION = "0011_user_invitations"
DESCRIPTION = "Create user_invitations table and indexes"

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS user_invitations (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash VARCHAR(64) NOT NULL UNIQUE,
        expires_at TIMESTAMPTZ NOT NULL,
        used_at TIMESTAMPTZ,
        revoked_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS ix_user_invitations_user_id ON user_invitations (user_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_user_invitations_token_hash ON user_invitations (token_hash)",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0011_user_invitations', 'Create user_invitations table and indexes')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
