import asyncio
import shutil
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_base.application.dtos import (
    BatchDetailResponse,
    BatchStatusCounts,
    DeleteAllIngestionResponse,
    IngestionJobSummary,
    UploadBatchResponse,
)
from app.modules.knowledge_base.application.errors import (
    BadRequestError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.knowledge_base.infrastructure.ingestion_service import (
    compute_content_hash,
    compute_sha256,
    find_or_create_category,
    unpack_uploaded_files,
)
from app.modules.knowledge_base.infrastructure.scope_repository import (
    get_accessible_org_unit_ids,
)


def _as_uuid(val: Any) -> UUID:
    return val if isinstance(val, UUID) else UUID(str(val))


def _row_to_job_summary(r: Any) -> IngestionJobSummary:
    return IngestionJobSummary(
        id=r.id,
        batch_id=r.batch_id,
        filename=r.filename,
        relative_path=r.relative_path,
        file_hash=r.file_hash,
        status=str(r.status),
        article_id=r.article_id,
        article_version_id=r.article_version_id,
        title=r.title,
        summary=r.summary,
        resolved_org_unit_id=r.resolved_org_unit_id,
        resolved_org_unit_name=r.org_unit_name,
        resolved_category_id=r.resolved_category_id,
        resolved_category_name=r.category_name,
        classification_source=r.classification_source,
        classification_confidence=(
            float(r.classification_confidence)
            if r.classification_confidence is not None
            else None
        ),
        chunk_count=r.chunk_count,
        error_message=r.error_message,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


class SqlAlchemyIngestionRepository:
    """SQLAlchemy adapter for bulk PDF/ZIP ingestion jobs and batch operations."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_upload_batch(
        self,
        *,
        raw_uploads: list[tuple[str, bytes]],
        uploaded_by: UUID,
        staging_dir: str,
    ) -> tuple[UploadBatchResponse, list[dict[str, str]]]:
        unpacked_pdfs, unpack_errors = unpack_uploaded_files(raw_uploads)
        if not unpacked_pdfs and not unpack_errors:
            raise BadRequestError("No valid PDF files found in the upload.")

        batch_id = uuid4()
        created_jobs: list[IngestionJobSummary] = []
        work_items: list[dict[str, str]] = []
        batch_staging_dir = Path(staging_dir) / str(batch_id)
        if unpacked_pdfs:
            await asyncio.to_thread(
                batch_staging_dir.mkdir, parents=True, exist_ok=True
            )

        for bad_name, err_msg in unpack_errors:
            job_id = uuid4()
            await self._session.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (
                        id, batch_id, filename, relative_path, file_hash,
                        status, error_message, uploaded_by
                    )
                    VALUES (
                        :id, :batch_id, :filename, :relative_path, :file_hash,
                        'failed', :err, :uploaded_by
                    )
                    """
                ),
                {
                    "id": job_id,
                    "batch_id": batch_id,
                    "filename": bad_name[:255],
                    "relative_path": bad_name,
                    "file_hash": compute_sha256(b""),
                    "err": err_msg,
                    "uploaded_by": uploaded_by,
                },
            )
            created_jobs.append(
                IngestionJobSummary(
                    id=job_id,
                    batch_id=batch_id,
                    filename=bad_name[:255],
                    relative_path=bad_name,
                    file_hash=compute_sha256(b""),
                    status="failed",
                    error_message=err_msg,
                )
            )

        for pdf in unpacked_pdfs:
            job_id = uuid4()
            file_hash = compute_sha256(pdf.raw_bytes)
            await self._session.execute(
                text(
                    """
                    INSERT INTO ingestion_jobs (
                        id, batch_id, filename, relative_path, file_hash,
                        status, uploaded_by
                    )
                    VALUES (
                        :id, :batch_id, :filename, :relative_path, :file_hash,
                        'pending', :uploaded_by
                    )
                    """
                ),
                {
                    "id": job_id,
                    "batch_id": batch_id,
                    "filename": pdf.filename[:255],
                    "relative_path": pdf.relative_path,
                    "file_hash": file_hash,
                    "uploaded_by": uploaded_by,
                },
            )
            created_jobs.append(
                IngestionJobSummary(
                    id=job_id,
                    batch_id=batch_id,
                    filename=pdf.filename[:255],
                    relative_path=pdf.relative_path,
                    file_hash=file_hash,
                    status="pending",
                )
            )
            staged_path = batch_staging_dir / f"{job_id}.pdf"
            await asyncio.to_thread(staged_path.write_bytes, pdf.raw_bytes)
            work_items.append(
                {
                    "job_id": str(job_id),
                    "filename": pdf.filename[:255],
                    "relative_path": pdf.relative_path,
                    "staged_path": str(staged_path),
                }
            )

        await self._session.commit()
        return UploadBatchResponse(batch_id=batch_id, jobs=created_jobs), work_items

    async def get_batch_detail(self, batch_id: UUID) -> BatchDetailResponse:
        rows = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        ij.id, ij.batch_id, ij.filename, ij.relative_path, ij.file_hash,
                        ij.status, ij.article_id, ij.article_version_id,
                        a.title, a.summary,
                        ij.resolved_org_unit_id, ou.name AS org_unit_name,
                        ij.resolved_category_id, c.name AS category_name,
                        ij.classification_source, ij.classification_confidence,
                        ij.chunk_count, ij.error_message, ij.created_at, ij.updated_at
                    FROM ingestion_jobs ij
                    LEFT JOIN articles a ON a.id = ij.article_id
                    LEFT JOIN organisation_units ou ON ou.id = ij.resolved_org_unit_id
                    LEFT JOIN categories c ON c.id = ij.resolved_category_id
                    WHERE ij.batch_id = :batch_id
                    ORDER BY ij.created_at ASC, ij.filename ASC
                    """
                ),
                {"batch_id": batch_id},
            )
        ).all()
        if not rows:
            raise NotFoundError(f"Ingestion batch '{batch_id}' was not found.")

        counts_map: dict[str, int] = {
            "pending": 0,
            "processing": 0,
            "ready_for_review": 0,
            "indexing": 0,
            "published": 0,
            "skipped_duplicate": 0,
            "failed": 0,
        }
        jobs: list[IngestionJobSummary] = []
        for r in rows:
            st = str(r.status)
            if st in counts_map:
                counts_map[st] += 1
            jobs.append(_row_to_job_summary(r))

        counts = BatchStatusCounts(total=len(jobs), **counts_map)
        return BatchDetailResponse(batch_id=batch_id, counts=counts, jobs=jobs)

    async def patch_job(
        self,
        *,
        job_id: UUID,
        user_id: UUID,
        title: str | None,
        summary: str | None,
        organisation_unit_id: UUID | None,
        category_id: UUID | None,
        category_name: str | None,
    ) -> IngestionJobSummary:
        job_row = (
            await self._session.execute(
                text(
                    """
                    SELECT ij.id, ij.batch_id, ij.filename, ij.relative_path, ij.file_hash,
                           ij.status, ij.article_id, ij.article_version_id,
                           ij.resolved_org_unit_id, ij.resolved_category_id,
                           a.title, a.summary, a.content
                    FROM ingestion_jobs ij
                    LEFT JOIN articles a ON a.id = ij.article_id
                    WHERE ij.id = :job_id
                    """
                ),
                {"job_id": job_id},
            )
        ).first()
        if job_row is None:
            raise NotFoundError(f"Ingestion job '{job_id}' was not found.")
        if job_row.article_id is None or job_row.article_version_id is None:
            raise BadRequestError(
                "Only jobs with a created draft article can be edited."
            )

        target_org_id = organisation_unit_id or job_row.resolved_org_unit_id
        if organisation_unit_id is not None:
            org_exists = (
                await self._session.execute(
                    text("SELECT 1 FROM organisation_units WHERE id = :id"),
                    {"id": organisation_unit_id},
                )
            ).first()
            if org_exists is None:
                raise NotFoundError(
                    f"Organisation unit '{organisation_unit_id}' was not found."
                )

        target_cat_id = category_id or job_row.resolved_category_id
        if category_id is not None:
            cat_exists = (
                await self._session.execute(
                    text("SELECT 1 FROM categories WHERE id = :id"),
                    {"id": category_id},
                )
            ).first()
            if cat_exists is None:
                raise NotFoundError(f"Category '{category_id}' was not found.")
        elif category_name is not None and target_org_id is not None:
            target_cat_id = await find_or_create_category(
                self._session,
                name=category_name,
                org_unit_id=_as_uuid(target_org_id),
                created_by=user_id,
            )

        new_title = title.strip() if title is not None else str(job_row.title)
        new_summary = summary if summary is not None else job_row.summary
        new_content_hash = compute_content_hash(new_title, str(job_row.content or ""))

        await self._session.execute(
            text(
                """
                UPDATE articles
                SET title = :title,
                    summary = :summary,
                    category_id = COALESCE(:cat_id, category_id),
                    organisation_unit_id = COALESCE(:org_id, organisation_unit_id),
                    updated_at = now()
                WHERE id = :article_id
                """
            ),
            {
                "title": new_title,
                "summary": new_summary,
                "cat_id": target_cat_id,
                "org_id": target_org_id,
                "article_id": job_row.article_id,
            },
        )
        await self._session.execute(
            text(
                """
                UPDATE article_versions
                SET title = :title,
                    summary = :summary,
                    content_hash = :content_hash,
                    updated_at = now()
                WHERE id = :version_id
                """
            ),
            {
                "title": new_title,
                "summary": new_summary,
                "content_hash": new_content_hash,
                "version_id": job_row.article_version_id,
            },
        )
        await self._session.execute(
            text(
                """
                UPDATE ingestion_jobs
                SET resolved_org_unit_id = COALESCE(:org_id, resolved_org_unit_id),
                    resolved_category_id = COALESCE(:cat_id, resolved_category_id),
                    classification_source = 'manual',
                    updated_at = now()
                WHERE id = :job_id
                """
            ),
            {"org_id": target_org_id, "cat_id": target_cat_id, "job_id": job_id},
        )
        await self._session.commit()

        updated = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        ij.id, ij.batch_id, ij.filename, ij.relative_path, ij.file_hash,
                        ij.status, ij.article_id, ij.article_version_id,
                        a.title, a.summary,
                        ij.resolved_org_unit_id, ou.name AS org_unit_name,
                        ij.resolved_category_id, c.name AS category_name,
                        ij.classification_source, ij.classification_confidence,
                        ij.chunk_count, ij.error_message, ij.created_at, ij.updated_at
                    FROM ingestion_jobs ij
                    LEFT JOIN articles a ON a.id = ij.article_id
                    LEFT JOIN organisation_units ou ON ou.id = ij.resolved_org_unit_id
                    LEFT JOIN categories c ON c.id = ij.resolved_category_id
                    WHERE ij.id = :job_id
                    """
                ),
                {"job_id": job_id},
            )
        ).one()
        return _row_to_job_summary(updated)

    async def queue_batch_publish(
        self,
        *,
        batch_id: UUID,
        job_ids_filter: list[UUID] | None,
    ) -> tuple[list[UUID], list[dict[str, str]]]:
        if job_ids_filter:
            rows = (
                await self._session.execute(
                    text(
                        """
                        SELECT id, article_id, article_version_id
                        FROM ingestion_jobs
                        WHERE batch_id = :batch_id
                          AND status IN ('ready_for_review', 'failed')
                          AND id = ANY(:job_ids)
                          AND article_id IS NOT NULL
                          AND article_version_id IS NOT NULL
                        """
                    ),
                    {"batch_id": batch_id, "job_ids": job_ids_filter},
                )
            ).all()
        else:
            rows = (
                await self._session.execute(
                    text(
                        """
                        SELECT id, article_id, article_version_id
                        FROM ingestion_jobs
                        WHERE batch_id = :batch_id
                          AND status IN ('ready_for_review', 'failed')
                          AND article_id IS NOT NULL
                          AND article_version_id IS NOT NULL
                        """
                    ),
                    {"batch_id": batch_id},
                )
            ).all()

        if not rows:
            return [], []

        selected_job_ids: list[UUID] = []
        index_items: list[dict[str, str]] = []
        for r in rows:
            jid = _as_uuid(r.id)
            aid = _as_uuid(r.article_id)
            vid = _as_uuid(r.article_version_id)
            selected_job_ids.append(jid)
            index_items.append(
                {
                    "job_id": str(jid),
                    "article_id": str(aid),
                    "article_version_id": str(vid),
                }
            )
            await self._session.execute(
                text(
                    """
                    UPDATE ingestion_jobs
                    SET status = 'indexing',
                        error_message = NULL,
                        updated_at = now()
                    WHERE id = :job_id
                    """
                ),
                {"job_id": jid},
            )

        await self._session.commit()
        return selected_job_ids, index_items

    async def delete_all_ingestion_data(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        delete_categories: bool,
        staging_dir: str,
    ) -> DeleteAllIngestionResponse:
        allowed_ids = await get_accessible_org_unit_ids(
            self._session, role_name, user_org_unit_id
        )
        if allowed_ids is not None and len(allowed_ids) == 0:
            raise ForbiddenError("You do not have access to any organisation unit.")

        if allowed_ids is None:
            chunks_res = await self._session.execute(
                text("DELETE FROM article_chunks RETURNING id")
            )
            jobs_res = await self._session.execute(
                text("DELETE FROM ingestion_jobs RETURNING batch_id")
            )
            await self._session.execute(
                text("UPDATE articles SET published_version_id = NULL")
            )
            versions_res = await self._session.execute(
                text("DELETE FROM article_versions RETURNING id")
            )
            articles_res = await self._session.execute(
                text("DELETE FROM articles RETURNING id")
            )
            deleted_categories = 0
            if delete_categories:
                cats_res = await self._session.execute(
                    text(
                        """
                        DELETE FROM categories c
                        WHERE NOT EXISTS (
                            SELECT 1 FROM articles a WHERE a.category_id = c.id
                        )
                        RETURNING c.id
                        """
                    )
                )
                deleted_categories = len(cats_res.all())
        else:
            org_list = list(allowed_ids)
            chunks_res = await self._session.execute(
                text(
                    """
                    DELETE FROM article_chunks
                    WHERE article_id IN (
                        SELECT id FROM articles WHERE organisation_unit_id = ANY(:org_ids)
                    )
                    RETURNING id
                    """
                ),
                {"org_ids": org_list},
            )
            jobs_res = await self._session.execute(
                text(
                    """
                    DELETE FROM ingestion_jobs
                    WHERE resolved_org_unit_id = ANY(:org_ids)
                       OR article_id IN (
                           SELECT id FROM articles WHERE organisation_unit_id = ANY(:org_ids)
                       )
                    RETURNING batch_id
                    """
                ),
                {"org_ids": org_list},
            )
            await self._session.execute(
                text(
                    """
                    UPDATE articles
                    SET published_version_id = NULL
                    WHERE organisation_unit_id = ANY(:org_ids)
                    """
                ),
                {"org_ids": org_list},
            )
            versions_res = await self._session.execute(
                text(
                    """
                    DELETE FROM article_versions
                    WHERE article_id IN (
                        SELECT id FROM articles WHERE organisation_unit_id = ANY(:org_ids)
                    )
                    RETURNING id
                    """
                ),
                {"org_ids": org_list},
            )
            articles_res = await self._session.execute(
                text(
                    """
                    DELETE FROM articles
                    WHERE organisation_unit_id = ANY(:org_ids)
                    RETURNING id
                    """
                ),
                {"org_ids": org_list},
            )
            deleted_categories = 0
            if delete_categories:
                cats_res = await self._session.execute(
                    text(
                        """
                        DELETE FROM categories c
                        WHERE c.organisation_unit_id = ANY(:org_ids)
                          AND NOT EXISTS (
                              SELECT 1 FROM articles a WHERE a.category_id = c.id
                          )
                        RETURNING c.id
                        """
                    ),
                    {"org_ids": org_list},
                )
                deleted_categories = len(cats_res.all())

        deleted_chunks = len(chunks_res.all())
        job_rows = jobs_res.all()
        deleted_jobs = len(job_rows)
        deleted_versions = len(versions_res.all())
        deleted_articles = len(articles_res.all())

        await self._session.commit()

        staging_root = Path(staging_dir)
        for row in job_rows:
            batch_dir = staging_root / str(row[0])
            if batch_dir.exists():
                await asyncio.to_thread(shutil.rmtree, batch_dir, True)

        return DeleteAllIngestionResponse(
            deleted_chunks=deleted_chunks,
            deleted_versions=deleted_versions,
            deleted_articles=deleted_articles,
            deleted_jobs=deleted_jobs,
            deleted_categories=deleted_categories,
        )
