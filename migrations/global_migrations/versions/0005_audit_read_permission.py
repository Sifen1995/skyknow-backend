"""add audit:read permission to public.permissions catalog

Revision ID: 0005_audit_read_permission
Revises: 0004_enable_pgvector
Create Date: 2026-12-25

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_audit_read_permission"
down_revision: str | None = "0004_enable_pgvector"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO public.permissions (code, module, description)
        VALUES
            ('audit:read', 'admin', 'View and export tenant audit logs')
        ON CONFLICT (code) DO NOTHING;
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM public.permissions WHERE code = 'audit:read';")
