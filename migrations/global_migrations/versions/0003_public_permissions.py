"""create public permissions catalog table and seed system permissions

Revision ID: 0003_public_permissions
Revises: 0002_add_secondary_color
Create Date: 2026-12-07

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_public_permissions"
down_revision: str | None = "0002_add_secondary_color"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS public.permissions (
            code VARCHAR(100) PRIMARY KEY,
            module VARCHAR(50) NOT NULL,
            description TEXT NOT NULL
        );
        """
    )
    op.execute(
        """
        INSERT INTO public.permissions (code, module, description)
        VALUES
            ('article:read', 'knowledge_base', 'Read published knowledge base articles'),
            ('article:create', 'knowledge_base', 'Create draft knowledge base articles'),
            ('article:edit', 'knowledge_base', 'Edit knowledge base articles'),
            ('article:review', 'knowledge_base', 'Review and approve or reject submitted articles'),
            ('article:publish', 'knowledge_base', 'Publish approved knowledge base articles'),
            ('article:delete', 'knowledge_base', 'Delete knowledge base articles'),
            ('category:manage', 'knowledge_base', 'Create, update, and delete article categories'),
            ('user:manage', 'admin', 'Manage tenant users and assignments'),
            ('org_unit:manage', 'admin', 'Create, update, and delete organisation units and unit types'),
            ('idp:manage', 'admin', 'Configure and manage SSO identity providers'),
            ('role:manage', 'admin', 'View and manage role permission assignments')
        ON CONFLICT (code) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.permissions;")
