"""add secondary_color column to tenants table

Revision ID: 0002_add_secondary_color
Revises: 0001_platform_admins
Create Date: 2026-11-30

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_add_secondary_color"
down_revision: str | None = "0001_platform_admins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
            ALTER TABLE public.tenants
                ADD COLUMN IF NOT EXISTS secondary_color VARCHAR(32);
        EXCEPTION
            WHEN undefined_table THEN null;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE public.tenants DROP COLUMN IF EXISTS secondary_color;")
