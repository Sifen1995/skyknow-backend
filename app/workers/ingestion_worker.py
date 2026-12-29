import asyncio
import logging
import shutil
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text

from app.ai_gateway.classifier import classify_document_with_llm
from app.ai_gateway.embeddings import generate_embeddings_768
from app.composition.database import session_factory
from app.composition.knowledge_base import (
    index_article_version,
    process_single_ingestion_job,
)
from app.config import settings
from app.core.db import set_tenant_search_path

logger = logging.getLogger(__name__)


async def extract_ingestion_batch(
    ctx: dict[str, Any],
    *,
    tenant_schema: str,
    batch_id: str,
    uploaded_by: str,
    items: list[dict[str, str]],
) -> dict[str, Any]:
    """Arq task: extract Markdown, classify, and create draft articles for staged PDFs."""
    semaphore = asyncio.Semaphore(3)
    uploader_uuid = UUID(uploaded_by)

    async def _run_one(item: dict[str, str]) -> None:
        job_id = UUID(item["job_id"])
        filename = item["filename"]
        relative_path = item["relative_path"]
        staged_path = Path(item["staged_path"])

        try:
            if not staged_path.exists():
                async with session_factory() as db:
                    await set_tenant_search_path(db, tenant_schema)
                    row = (
                        await db.execute(
                            text("SELECT status FROM ingestion_jobs WHERE id = :id"),
                            {"id": job_id},
                        )
                    ).first()
                    if row is not None and str(row[0]) in {
                        "ready_for_review",
                        "skipped_duplicate",
                        "indexing",
                        "published",
                    }:
                        return
                    await db.execute(
                        text(
                            """
                            UPDATE ingestion_jobs
                            SET status = 'failed',
                                error_message = 'Staged PDF file not found on worker.',
                                updated_at = now()
                            WHERE id = :id
                            """
                        ),
                        {"id": job_id},
                    )
                    await db.commit()
                return

            raw_bytes = await asyncio.to_thread(staged_path.read_bytes)
            await process_single_ingestion_job(
                db_factory=session_factory,
                tenant_schema=tenant_schema,
                job_id=job_id,
                filename=filename,
                relative_path=relative_path,
                raw_bytes=raw_bytes,
                uploaded_by=uploader_uuid,
                semaphore=semaphore,
                llm_classifier=classify_document_with_llm,
            )
        finally:
            staged_path.unlink(missing_ok=True)

    try:
        await asyncio.gather(*(_run_one(item) for item in items))
    finally:
        batch_dir = Path(settings.INGESTION_STAGING_DIR) / batch_id
        shutil.rmtree(batch_dir, ignore_errors=True)

    return {"batch_id": batch_id, "processed": len(items)}


async def index_ingestion_batch(
    ctx: dict[str, Any],
    *,
    tenant_schema: str,
    items: list[dict[str, str]],
    published_by: str | None = None,
) -> dict[str, Any]:
    """Arq task: atomically vector-index and publish articles into article_chunks."""
    semaphore = asyncio.Semaphore(3)
    publisher_uuid = UUID(published_by) if published_by else None

    async def _index_one(item: dict[str, str]) -> None:
        job_id = UUID(item["job_id"])
        article_id = UUID(item["article_id"])
        version_id = UUID(item["article_version_id"])

        async with semaphore, session_factory() as db:
            try:
                await set_tenant_search_path(db, tenant_schema)
                row = (
                    await db.execute(
                        text("SELECT status FROM ingestion_jobs WHERE id = :id"),
                        {"id": job_id},
                    )
                ).first()
                if row is not None and str(row[0]) == "published":
                    return

                chunk_count = await index_article_version(
                    db,
                    tenant_schema,
                    article_id,
                    version_id,
                    embedder=generate_embeddings_768,
                    commit=False,
                )
                await set_tenant_search_path(db, tenant_schema)
                await db.execute(
                    text(
                        """
                        UPDATE article_versions
                        SET status = 'published',
                            published_by = COALESCE(:publisher_id, published_by),
                            published_at = now(),
                            updated_at = now()
                        WHERE id = :version_id
                        """
                    ),
                    {"publisher_id": publisher_uuid, "version_id": version_id},
                )
                await db.execute(
                    text(
                        """
                        UPDATE articles
                        SET status = 'published',
                            published_version_id = :version_id,
                            published_at = now(),
                            updated_at = now()
                        WHERE id = :article_id
                        """
                    ),
                    {"version_id": version_id, "article_id": article_id},
                )
                await db.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET status = 'published',
                            chunk_count = :chunk_count,
                            error_message = NULL,
                            updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job_id, "chunk_count": chunk_count},
                )
                await db.commit()
            except Exception as exc:
                logger.exception("Indexing job %s failed", job_id)
                await db.rollback()
                await set_tenant_search_path(db, tenant_schema)
                await db.execute(
                    text("DELETE FROM article_chunks WHERE article_id = :article_id"),
                    {"article_id": article_id},
                )
                await db.execute(
                    text(
                        """
                        UPDATE article_versions
                        SET status = 'draft',
                            published_by = NULL,
                            published_at = NULL,
                            updated_at = now()
                        WHERE id = :version_id
                        """
                    ),
                    {"version_id": version_id},
                )
                await db.execute(
                    text(
                        """
                        UPDATE articles
                        SET status = 'draft',
                            published_version_id = NULL,
                            published_at = NULL,
                            updated_at = now()
                        WHERE id = :article_id
                        """
                    ),
                    {"article_id": article_id},
                )
                await db.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET status = 'failed',
                            chunk_count = 0,
                            error_message = :err,
                            updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job_id, "err": str(exc)[:500]},
                )
                await db.commit()

    await asyncio.gather(*(_index_one(item) for item in items))
    return {"indexed": len(items)}


async def index_article(
    ctx: dict[str, Any],
    *,
    tenant_schema: str,
    article_id: str,
    article_version_id: str,
) -> dict[str, Any]:
    """Arq task: atomically chunk and vector-index a single published article version."""
    aid = UUID(article_id)
    vid = UUID(article_version_id)
    async with session_factory() as db:
        await set_tenant_search_path(db, tenant_schema)
        chunk_count = await index_article_version(
            db,
            tenant_schema,
            aid,
            vid,
            embedder=generate_embeddings_768,
        )
    return {
        "article_id": article_id,
        "article_version_id": article_version_id,
        "chunk_count": chunk_count,
    }
