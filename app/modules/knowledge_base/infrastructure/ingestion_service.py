import asyncio
import hashlib
import io
import logging
import re
import secrets
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from uuid import UUID, uuid4

import pymupdf
import pymupdf4llm
from sqlalchemy import column, select, text
from sqlalchemy import table as sa_table
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import set_tenant_search_path

_SLUG_TABLES = {
    "articles": sa_table("articles", column("slug")),
    "categories": sa_table("categories", column("slug")),
}

logger = logging.getLogger(__name__)


class DocumentClassifierPort(Protocol):
    """Callback protocol for LLM-based document classification."""

    async def __call__(
        self,
        *,
        title: str,
        content_excerpt: str,
        org_units: list[tuple[UUID, str]],
        categories: list[tuple[UUID, str, UUID]],
    ) -> tuple[UUID, str, Decimal] | None: ...


class EmptyPDFTextError(Exception):
    """Raised when a PDF contains no extractable text (e.g. scanned image-only PDF)."""


@dataclass(frozen=True)
class UnpackedPDF:
    filename: str
    relative_path: str
    raw_bytes: bytes


@dataclass(frozen=True)
class ClassificationResult:
    org_unit_id: UUID
    category_id: UUID
    source: str
    confidence: Decimal


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def slugify(value: str, *, max_length: int = 240, default: str = "item") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not slug:
        slug = default
    return slug[:max_length].rstrip("-") or default


def unpack_uploaded_files(
    files: list[tuple[str, bytes]],
) -> tuple[list[UnpackedPDF], list[tuple[str, str]]]:
    """Unpack uploaded PDFs and ZIP archives safely (guarding against Zip Slip).

    Returns (unpacked_pdfs, invalid_archive_errors).
    """
    pdfs: list[UnpackedPDF] = []
    errors: list[tuple[str, str]] = []

    for orig_name, raw_bytes in files:
        safe_name = Path(orig_name or "document.pdf").name
        lower_name = safe_name.lower()

        if lower_name.endswith(".pdf"):
            pdfs.append(
                UnpackedPDF(
                    filename=safe_name,
                    relative_path=safe_name,
                    raw_bytes=raw_bytes,
                )
            )
        elif lower_name.endswith(".zip"):
            try:
                zip_pdf_count = 0
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        norm = info.filename.replace("\\", "/")
                        pure = PurePosixPath(norm)
                        if pure.is_absolute() or ".." in pure.parts:
                            logger.warning(
                                "Skipping unsafe ZIP entry (Zip Slip guard): %s",
                                info.filename,
                            )
                            continue
                        if any(
                            part == "__MACOSX" or part.startswith(".")
                            for part in pure.parts
                        ):
                            continue
                        if not pure.name.lower().endswith(".pdf"):
                            continue
                        entry_bytes = zf.read(info)
                        pdfs.append(
                            UnpackedPDF(
                                filename=pure.name,
                                relative_path=str(pure),
                                raw_bytes=entry_bytes,
                            )
                        )
                        zip_pdf_count += 1
                if zip_pdf_count == 0:
                    errors.append(
                        (safe_name, "ZIP archive contains no valid PDF files.")
                    )
            except zipfile.BadZipFile:
                errors.append((safe_name, "Invalid or corrupted ZIP archive."))
        else:
            errors.append(
                (safe_name, "Unsupported file type. Only .pdf and .zip are allowed.")
            )

    return pdfs, errors


def _extract_markdown_sync(raw_bytes: bytes) -> tuple[str, str | None]:
    doc: Any = pymupdf.open(stream=raw_bytes, filetype="pdf")  # type: ignore[no-untyped-call]
    try:
        metadata = doc.metadata or {}
        pdf_title = metadata.get("title")
        clean_pdf_title = (
            str(pdf_title).strip() if isinstance(pdf_title, str) and pdf_title else None
        )
        markdown: str = pymupdf4llm.to_markdown(doc)
        return markdown, clean_pdf_title
    finally:
        doc.close()


async def extract_markdown_from_pdf(raw_bytes: bytes) -> tuple[str, str | None]:
    markdown, pdf_title = await asyncio.to_thread(_extract_markdown_sync, raw_bytes)
    if not markdown or not markdown.strip():
        raise EmptyPDFTextError("No extractable text found in PDF.")
    return markdown.strip(), pdf_title


def derive_title(markdown: str, pdf_meta_title: str | None, filename: str) -> str:
    for line in markdown.splitlines():
        match = re.match(r"^\s*#\s+(.+?)\s*$", line)
        if match:
            heading = match.group(1).strip()
            if heading:
                return heading[:255]
    if pdf_meta_title:
        return pdf_meta_title[:255]
    stem = Path(filename).stem
    cleaned = re.sub(r"[_-]+", " ", stem).strip()
    return (cleaned.title() if cleaned else filename)[:255]


def derive_summary(markdown: str, max_chars: int = 200) -> str | None:
    in_code_block = False
    paragraph_lines: list[str] = []

    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if line.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue
        if not line:
            if paragraph_lines:
                break
            continue
        if line.startswith("#") or re.match(r"^[-*_]{3,}$", line):
            if paragraph_lines:
                break
            continue
        paragraph_lines.append(line)

    if not paragraph_lines:
        return None
    joined = re.sub(r"\s+", " ", " ".join(paragraph_lines)).strip()
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 3].rstrip() + "..."


async def ensure_unique_slug(
    db: AsyncSession, *, table: str, base_slug: str, max_len: int
) -> str:
    tbl = _SLUG_TABLES[table]
    candidate = base_slug[:max_len]
    for _ in range(10):
        res = await db.execute(
            select(1).select_from(tbl).where(tbl.c.slug == candidate).limit(1)
        )
        if res.first() is None:
            return candidate
        suffix = f"-{secrets.token_hex(3)}"
        candidate = f"{base_slug[: max_len - len(suffix)]}{suffix}"
    return f"{base_slug[: max_len - 9]}-{secrets.token_hex(4)}"


async def find_or_create_category(
    db: AsyncSession,
    *,
    name: str,
    org_unit_id: UUID,
    created_by: UUID,
    parent_id: UUID | None = None,
) -> UUID:
    clean_name = name.strip()[:150] or "General"
    existing = await db.execute(
        text(
            """
            SELECT id FROM categories
            WHERE LOWER(name) = LOWER(:name) AND organisation_unit_id = :org_unit_id
            LIMIT 1
            """
        ),
        {"name": clean_name, "org_unit_id": org_unit_id},
    )
    row = existing.first()
    if row is not None:
        return row[0] if isinstance(row[0], UUID) else UUID(str(row[0]))

    base_slug = slugify(clean_name, max_length=150, default="category")
    unique_slug = await ensure_unique_slug(
        db, table="categories", base_slug=base_slug, max_len=160
    )
    cat_id = uuid4()
    await db.execute(
        text(
            """
            INSERT INTO categories (id, name, slug, parent_id, organisation_unit_id, created_by)
            VALUES (:id, :name, :slug, :parent_id, :org_unit_id, :created_by)
            """
        ),
        {
            "id": cat_id,
            "name": clean_name,
            "slug": unique_slug,
            "parent_id": parent_id,
            "org_unit_id": org_unit_id,
            "created_by": created_by,
        },
    )
    return cat_id


async def classify_document(
    db: AsyncSession,
    *,
    relative_path: str,
    title: str,
    content: str,
    created_by: UUID,
    llm_classifier: DocumentClassifierPort | None = None,
) -> ClassificationResult:
    """3-tier auto-classification: Folder Path -> LLM -> Root Org Unit Fallback."""
    org_rows = (
        await db.execute(
            text(
                "SELECT id, name, parent_id FROM organisation_units ORDER BY created_at ASC"
            )
        )
    ).all()
    org_units: list[tuple[UUID, str]] = [
        (r[0] if isinstance(r[0], UUID) else UUID(str(r[0])), str(r[1]))
        for r in org_rows
    ]
    org_by_lower = {name.strip().lower(): uid for uid, name in org_units}

    cat_rows = (
        await db.execute(text("SELECT id, name, organisation_unit_id FROM categories"))
    ).all()
    categories: list[tuple[UUID, str, UUID]] = [
        (
            r[0] if isinstance(r[0], UUID) else UUID(str(r[0])),
            str(r[1]),
            r[2] if isinstance(r[2], UUID) else UUID(str(r[2])),
        )
        for r in cat_rows
    ]

    # Tier 1: Folder Path
    dir_parts = list(PurePosixPath(relative_path).parts[:-1])
    if dir_parts:
        matched_org_id: UUID | None = None
        remaining_parts: list[str] = []
        for part in dir_parts:
            uid = org_by_lower.get(part.strip().lower())
            if uid is not None:
                matched_org_id = uid
            else:
                remaining_parts.append(part.strip())

        if matched_org_id is not None:
            cat_name = remaining_parts[-1] if remaining_parts else "General"
            cat_id = await find_or_create_category(
                db,
                name=cat_name,
                org_unit_id=matched_org_id,
                created_by=created_by,
            )
            return ClassificationResult(
                org_unit_id=matched_org_id,
                category_id=cat_id,
                source="folder_path",
                confidence=Decimal("1.00"),
            )

        # Single folder matching an existing category name
        folder_lower = dir_parts[-1].strip().lower()
        for existing_cat_id, existing_cat_name, existing_org_id in categories:
            if existing_cat_name.strip().lower() == folder_lower:
                return ClassificationResult(
                    org_unit_id=existing_org_id,
                    category_id=existing_cat_id,
                    source="folder_path",
                    confidence=Decimal("1.00"),
                )

    # Tier 2: LLM Structured Classification (injected from app.ai_gateway)
    if llm_classifier is not None:
        words = content.split()
        excerpt = " ".join(words[:500])
        llm_result = await llm_classifier(
            title=title,
            content_excerpt=excerpt,
            org_units=org_units,
            categories=categories,
        )
        if llm_result is not None:
            llm_org_id, llm_cat_name, llm_conf = llm_result
            cat_id = await find_or_create_category(
                db,
                name=llm_cat_name,
                org_unit_id=llm_org_id,
                created_by=created_by,
            )
            return ClassificationResult(
                org_unit_id=llm_org_id,
                category_id=cat_id,
                source="llm",
                confidence=llm_conf,
            )

    # Tier 3: Fallback to root organisation unit + General category
    root_org_id: UUID | None = None
    for row in org_rows:
        if row[2] is None:
            root_org_id = row[0] if isinstance(row[0], UUID) else UUID(str(row[0]))
            break
    if root_org_id is None and org_units:
        root_org_id = org_units[0][0]
    if root_org_id is None:
        raise RuntimeError("No organisation_units exist in the tenant schema.")

    fallback_cat_id = await find_or_create_category(
        db,
        name="General",
        org_unit_id=root_org_id,
        created_by=created_by,
    )
    return ClassificationResult(
        org_unit_id=root_org_id,
        category_id=fallback_cat_id,
        source="fallback",
        confidence=Decimal("0.00"),
    )


async def process_single_ingestion_job(
    *,
    db_factory: async_sessionmaker[AsyncSession] | Callable[[], Any],
    tenant_schema: str,
    job_id: UUID,
    filename: str,
    relative_path: str,
    raw_bytes: bytes,
    uploaded_by: UUID,
    semaphore: asyncio.Semaphore,
    llm_classifier: DocumentClassifierPort | None = None,
) -> None:
    """Process one PDF ingestion job under a concurrency semaphore."""
    async with semaphore:  # noqa: SIM117
        async with db_factory() as db:
            try:
                await set_tenant_search_path(db, tenant_schema)

                # Idempotency guard across Arq retries
                existing_status = (
                    await db.execute(
                        text("SELECT status FROM ingestion_jobs WHERE id = :job_id"),
                        {"job_id": job_id},
                    )
                ).first()
                if existing_status is not None and str(existing_status[0]) in {
                    "ready_for_review",
                    "skipped_duplicate",
                    "indexing",
                    "published",
                }:
                    return

                file_hash = compute_sha256(raw_bytes)

                # Deduplication check against articles.source_file_hash
                dup = await db.execute(
                    text(
                        "SELECT id FROM articles WHERE source_file_hash = :file_hash LIMIT 1"
                    ),
                    {"file_hash": file_hash},
                )
                if dup.first() is not None:
                    await db.execute(
                        text(
                            """
                            UPDATE ingestion_jobs
                            SET status = 'skipped_duplicate', updated_at = now()
                            WHERE id = :job_id
                            """
                        ),
                        {"job_id": job_id},
                    )
                    await db.commit()
                    return

                await db.execute(
                    text(
                        "UPDATE ingestion_jobs SET status = 'processing', updated_at = now() WHERE id = :job_id"
                    ),
                    {"job_id": job_id},
                )
                await db.commit()

                markdown, pdf_meta_title = await extract_markdown_from_pdf(raw_bytes)
                title = derive_title(markdown, pdf_meta_title, filename)
                summary = derive_summary(markdown)
                base_slug = slugify(title, max_length=250, default="article")
                article_slug = await ensure_unique_slug(
                    db, table="articles", base_slug=base_slug, max_len=260
                )
                content_hash = compute_content_hash(title, markdown)

                classification = await classify_document(
                    db,
                    relative_path=relative_path,
                    title=title,
                    content=markdown,
                    created_by=uploaded_by,
                    llm_classifier=llm_classifier,
                )

                article_id = uuid4()
                version_id = uuid4()
                await db.execute(
                    text(
                        """
                        INSERT INTO articles (
                            id, title, slug, summary, content, category_id,
                            organisation_unit_id, author_id, status, source_file_hash
                        )
                        VALUES (
                            :id, :title, :slug, :summary, :content, :category_id,
                            :org_unit_id, :author_id, 'draft', :source_file_hash
                        )
                        """
                    ),
                    {
                        "id": article_id,
                        "title": title,
                        "slug": article_slug,
                        "summary": summary,
                        "content": markdown,
                        "category_id": classification.category_id,
                        "org_unit_id": classification.org_unit_id,
                        "author_id": uploaded_by,
                        "source_file_hash": file_hash,
                    },
                )
                await db.execute(
                    text(
                        """
                        INSERT INTO article_versions (
                            id, article_id, version_number, title, summary, content,
                            content_hash, status, created_by
                        )
                        VALUES (
                            :id, :article_id, 1, :title, :summary, :content,
                            :content_hash, 'draft', :created_by
                        )
                        """
                    ),
                    {
                        "id": version_id,
                        "article_id": article_id,
                        "title": title,
                        "summary": summary,
                        "content": markdown,
                        "content_hash": content_hash,
                        "created_by": uploaded_by,
                    },
                )
                await db.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET article_id = :article_id,
                            article_version_id = :version_id,
                            resolved_org_unit_id = :org_unit_id,
                            resolved_category_id = :category_id,
                            classification_source = :source,
                            classification_confidence = :confidence,
                            status = 'ready_for_review',
                            updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {
                        "job_id": job_id,
                        "article_id": article_id,
                        "version_id": version_id,
                        "org_unit_id": classification.org_unit_id,
                        "category_id": classification.category_id,
                        "source": classification.source,
                        "confidence": classification.confidence,
                    },
                )
                await db.commit()
            except EmptyPDFTextError as exc:
                await db.rollback()
                await set_tenant_search_path(db, tenant_schema)
                await db.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET status = 'failed', error_message = :err, updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job_id, "err": str(exc)},
                )
                await db.commit()
            except Exception as exc:
                logger.exception("Ingestion job %s failed", job_id)
                await db.rollback()
                await set_tenant_search_path(db, tenant_schema)
                await db.execute(
                    text(
                        """
                        UPDATE ingestion_jobs
                        SET status = 'failed', error_message = :err, updated_at = now()
                        WHERE id = :job_id
                        """
                    ),
                    {"job_id": job_id, "err": str(exc)[:500]},
                )
                await db.commit()
