"""
Tenant Schema Migration: 0006_article_versions_and_ingestion_jobs
Creates article_versions and ingestion_jobs tables and links articles to published_version_id.
"""

from sqlalchemy import text

VERSION = "0006_article_versions_and_ingestion_jobs"
DESCRIPTION = "Create article_versions and ingestion_jobs tables and alter articles"

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS article_versions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        article_id UUID NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL,
        title VARCHAR(255) NOT NULL,
        summary TEXT,
        content TEXT NOT NULL,
        content_hash VARCHAR(64) NOT NULL,
        status VARCHAR(30) NOT NULL DEFAULT 'draft'
            CHECK (status IN ('draft', 'in_review', 'published', 'superseded', 'rejected')),
        change_note TEXT,
        created_by UUID NOT NULL REFERENCES users(id),
        reviewed_by UUID REFERENCES users(id),
        published_by UUID REFERENCES users(id),
        published_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (article_id, version_number)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_article_versions_article_id ON article_versions(article_id)",
    "CREATE INDEX IF NOT EXISTS idx_article_versions_status ON article_versions(status)",
    """ALTER TABLE articles
        ADD COLUMN IF NOT EXISTS published_version_id UUID
            REFERENCES article_versions(id) ON DELETE SET NULL,
        ADD COLUMN IF NOT EXISTS source_file_hash VARCHAR(64)""",
    "CREATE INDEX IF NOT EXISTS idx_articles_published_version_id ON articles(published_version_id)",
    "CREATE INDEX IF NOT EXISTS idx_articles_source_file_hash ON articles(source_file_hash)",
    """CREATE TABLE IF NOT EXISTS ingestion_jobs (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        batch_id UUID NOT NULL,
        article_id UUID REFERENCES articles(id) ON DELETE SET NULL,
        article_version_id UUID REFERENCES article_versions(id) ON DELETE SET NULL,
        filename VARCHAR(255) NOT NULL,
        relative_path TEXT,
        file_hash VARCHAR(64) NOT NULL,
        resolved_org_unit_id UUID REFERENCES organisation_units(id) ON DELETE SET NULL,
        resolved_category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
        classification_source VARCHAR(30)
            CHECK (classification_source IN ('folder_path', 'llm', 'fallback', 'manual')),
        classification_confidence NUMERIC(3, 2)
            CHECK (classification_confidence >= 0.00 AND classification_confidence <= 1.00),
        status VARCHAR(30) NOT NULL DEFAULT 'pending'
            CHECK (status IN (
                'pending',
                'processing',
                'ready_for_review',
                'indexing',
                'published',
                'skipped_duplicate',
                'failed'
            )),
        chunk_count INTEGER NOT NULL DEFAULT 0,
        error_message TEXT,
        uploaded_by UUID NOT NULL REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_batch_id ON ingestion_jobs(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_status ON ingestion_jobs(status)",
    "CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_file_hash ON ingestion_jobs(file_hash)",
    "CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_article_id ON ingestion_jobs(article_id)",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0006_article_versions_and_ingestion_jobs', 'Create article_versions and ingestion_jobs tables and alter articles')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
