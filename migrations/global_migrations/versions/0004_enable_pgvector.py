"""enable pgvector extension in public schema

Revision ID: 0004_enable_pgvector
Revises: 0003_public_permissions
Create Date: 2026-12-08

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_enable_pgvector"
down_revision: str | None = "0003_public_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS vector;")
