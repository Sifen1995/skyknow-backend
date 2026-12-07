"""
Tenant Schema Migration: 0003_system_roles_viewer
Adds 'viewer' to system_role_enum, adds is_system column to roles,
and seeds default system roles (viewer, author, reviewer, publisher, admin).
"""

from sqlalchemy import text

VERSION = "0003_system_roles_viewer"
DESCRIPTION = "Add is_system to roles and seed default system roles including viewer"

ENUM_STATEMENTS = [
    "ALTER TYPE system_role_enum ADD VALUE IF NOT EXISTS 'viewer'",
]

STATEMENTS = [
    "ALTER TABLE roles ADD COLUMN IF NOT EXISTS is_system BOOLEAN NOT NULL DEFAULT false",
    """INSERT INTO roles (name, scope, description, is_system)
    VALUES
        ('viewer', 'own_unit', 'Read-Only Viewer', true),
        ('author', 'own_unit', 'Content Author', true),
        ('reviewer', 'unit_and_below', 'Content Reviewer', true),
        ('publisher', 'unit_and_below', 'Content Publisher', true),
        ('admin', 'company', 'Full Platform Administrator', true)
    ON CONFLICT (name, scope) DO UPDATE SET is_system = true""",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0003_system_roles_viewer', 'Add is_system to roles and seed default system roles including viewer')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in ENUM_STATEMENTS:
        await conn.execute(text(stmt))
    # PostgreSQL requires committing ALTER TYPE ... ADD VALUE before referencing the new enum value.
    await conn.commit()

    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
