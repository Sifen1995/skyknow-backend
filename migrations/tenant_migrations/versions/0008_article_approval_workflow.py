"""
Tenant Schema Migration: 0008_article_approval_workflow
Adds 'approved' and 'rejected' statuses to articles/article_versions and
adds reviewed_at and review_note columns to article_versions.
"""

from sqlalchemy import text

VERSION = "0008_article_approval_workflow"
DESCRIPTION = "Add approved/rejected statuses and reviewer tracking columns to articles and article_versions"

STATEMENTS = [
    "ALTER TABLE articles DROP CONSTRAINT IF EXISTS articles_status_check",
    """ALTER TABLE articles
        ADD CONSTRAINT articles_status_check
        CHECK (status IN ('draft', 'in_review', 'approved', 'rejected', 'published', 'archived'))""",
    "ALTER TABLE article_versions DROP CONSTRAINT IF EXISTS article_versions_status_check",
    """ALTER TABLE article_versions
        ADD CONSTRAINT article_versions_status_check
        CHECK (status IN ('draft', 'in_review', 'approved', 'published', 'superseded', 'rejected'))""",
    "ALTER TABLE article_versions ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ",
    "ALTER TABLE article_versions ADD COLUMN IF NOT EXISTS review_note TEXT",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0008_article_approval_workflow', 'Add approved/rejected statuses and reviewer tracking columns to articles and article_versions')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
