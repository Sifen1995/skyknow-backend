"""
Tenant Schema Migration: 0007_article_chunks
Creates the article_chunks table with 768-dim pgvector embedding column.
"""

from sqlalchemy import text

VERSION = "0007_article_chunks"
DESCRIPTION = "Create article_chunks table with vector(768) embeddings"

STATEMENTS = [
    "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public",
    """CREATE TABLE IF NOT EXISTS article_chunks (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        article_id UUID NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
        article_version_id UUID NOT NULL REFERENCES article_versions(id) ON DELETE CASCADE,
        chunk_index INTEGER NOT NULL,
        content TEXT NOT NULL,
        metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
        embedding public.vector(768) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (article_version_id, chunk_index)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_article_chunks_article_id ON article_chunks(article_id)",
    "CREATE INDEX IF NOT EXISTS idx_article_chunks_version_id ON article_chunks(article_version_id)",
    "CREATE INDEX IF NOT EXISTS idx_article_chunks_embedding_hnsw ON article_chunks USING hnsw (embedding public.vector_cosine_ops)",
    """INSERT INTO schema_versions (version, description)
    VALUES ('0007_article_chunks', 'Create article_chunks table with vector(768) embeddings')
    ON CONFLICT (version) DO NOTHING""",
]


async def upgrade(conn) -> None:
    """Execute against a tenant-scoped AsyncSession."""
    for stmt in STATEMENTS:
        await conn.execute(text(stmt))
