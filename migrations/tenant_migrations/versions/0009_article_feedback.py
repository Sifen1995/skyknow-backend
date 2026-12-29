"""
Tenant Schema Migration: 0009_article_feedback
Creates article_feedback table with a partial unique index allowing one open
feedback entry per (article_id, submitted_by) at a time. Once resolved or
dismissed, the user may submit another feedback entry on the article.
"""

from sqlalchemy import text

VERSION = "0009_article_feedback"
DESCRIPTION = "Create article_feedback table and indexes"

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS article_feedback (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        article_id UUID NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
        article_version_id UUID NOT NULL REFERENCES article_versions(id) ON DELETE CASCADE,
        submitted_by UUID NOT NULL REFERENCES users(id),
        is_helpful BOOLEAN NOT NULL,
        reason_tag VARCHAR(30)
            CHECK (reason_tag IN ('outdated', 'unclear', 'incorrect', 'missing_info')),
        comment TEXT,
        status VARCHAR(20) NOT NULL DEFAULT 'open'
            CHECK (status IN ('open', 'resolved', 'dismissed')),
        resolved_by UUID REFERENCES users(id),
        resolved_in_version_id UUID REFERENCES article_versions(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        resolved_at TIMESTAMPTZ
    )""",
    "CREATE INDEX IF NOT EXISTS idx_article_feedback_article_id ON article_feedback(article_id)",
    "CREATE INDEX IF NOT EXISTS idx_article_feedback_version_id ON article_feedback(article_version_id)",
    "CREATE INDEX IF NOT EXISTS idx_article_feedback_status ON article_feedback(status)",
    "CREATE INDEX IF NOT EXISTS idx_article_feedback_submitted_by ON article_feedback(submitted_by)",
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_article_feedback_open_per_user
        ON article_feedback (article_id, submitted_by)
        WHERE status = 'open'""",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0009_article_feedback', 'Create article_feedback table and indexes')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
