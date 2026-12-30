"""
Tenant Schema Migration: 0004_role_permissions
Creates the role_permissions join table and seeds default role-to-permission mappings.
"""

from sqlalchemy import text

VERSION = "0004_role_permissions"
DESCRIPTION = "Create role_permissions join table and seed default role permissions"

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS role_permissions (
        role_id UUID NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
        permission_code VARCHAR(100) NOT NULL REFERENCES public.permissions(code) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (role_id, permission_code)
    )""",
    """INSERT INTO role_permissions (role_id, permission_code)
    SELECT r.id, v.permission_code
    FROM roles r
    JOIN (
        VALUES
            ('viewer', 'article:read'),
            ('author', 'article:read'),
            ('author', 'article:create'),
            ('author', 'article:edit'),
            ('reviewer', 'article:read'),
            ('reviewer', 'article:review'),
            ('publisher', 'article:read'),
            ('publisher', 'article:publish'),
            ('publisher', 'category:manage'),
            ('admin', 'article:read'),
            ('admin', 'article:create'),
            ('admin', 'article:edit'),
            ('admin', 'article:review'),
            ('admin', 'article:publish'),
            ('admin', 'article:delete'),
            ('admin', 'category:manage'),
            ('admin', 'user:manage'),
            ('admin', 'org_unit:manage'),
            ('admin', 'idp:manage'),
            ('admin', 'role:manage')
    ) AS v(role_name, permission_code)
        ON r.name::text = v.role_name
    JOIN public.permissions p
        ON p.code = v.permission_code
    ON CONFLICT (role_id, permission_code) DO NOTHING""",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0004_role_permissions', 'Create role_permissions join table and seed default role permissions')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
