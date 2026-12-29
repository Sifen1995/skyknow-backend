"""
Tenant Schema Migration: 0005_categories_and_articles
Creates the categories and articles tables for the Knowledge Base.
"""

from sqlalchemy import text

VERSION = "0005_categories_and_articles"
DESCRIPTION = "Create categories and articles tables for knowledge base"

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS categories (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        name VARCHAR(150) NOT NULL,
        slug VARCHAR(160) NOT NULL UNIQUE,
        description TEXT,
        parent_id UUID REFERENCES categories(id) ON DELETE SET NULL,
        organisation_unit_id UUID NOT NULL REFERENCES organisation_units(id) ON DELETE RESTRICT,
        created_by UUID REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (id != parent_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_categories_parent_id ON categories (parent_id)",
    "CREATE INDEX IF NOT EXISTS ix_categories_org_unit_id ON categories (organisation_unit_id)",
    """CREATE TABLE IF NOT EXISTS articles (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        title VARCHAR(255) NOT NULL,
        slug VARCHAR(260) NOT NULL UNIQUE,
        summary TEXT,
        content TEXT NOT NULL,
        category_id UUID NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
        organisation_unit_id UUID NOT NULL REFERENCES organisation_units(id) ON DELETE RESTRICT,
        author_id UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        status VARCHAR(30) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'published', 'archived')),
        published_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS ix_articles_category_id ON articles (category_id)",
    "CREATE INDEX IF NOT EXISTS ix_articles_org_unit_id ON articles (organisation_unit_id)",
    "CREATE INDEX IF NOT EXISTS ix_articles_author_id ON articles (author_id)",
    "CREATE INDEX IF NOT EXISTS ix_articles_status ON articles (status)",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0005_categories_and_articles', 'Create categories and articles tables for knowledge base')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
