import io
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_current_user,
    get_tenant_context,
)
from app.composition.redis import get_arq_redis
from app.config import settings
from app.main import app
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import Permission
from app.modules.knowledge_base.infrastructure.ingestion_service import (
    EmptyPDFTextError,
    compute_content_hash,
    compute_sha256,
    derive_summary,
    derive_title,
    extract_markdown_from_pdf,
    process_single_ingestion_job,
    unpack_uploaded_files,
)
from app.modules.knowledge_base.infrastructure.rag_indexer import (
    chunk_markdown,
    index_article_version,
)
from app.routers.security import require_trusted_origin


@pytest.fixture(autouse=True)
def _mock_audit_events() -> object:
    with patch("app.routers.knowledge_base.record_audit_event", new=AsyncMock()):
        yield


def _make_pdf_bytes(text_body: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text_body:
        page.insert_text((72, 72), text_body)
    data = doc.tobytes()
    doc.close()
    return data


def test_unpack_uploaded_files_handles_zip_slip_macosx_and_pdfs() -> None:
    pdf_bytes = _make_pdf_bytes("Fiber Cut Playbook")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Network Operations/Incident Playbooks/fiber-cut.pdf", pdf_bytes)
        zf.writestr("__MACOSX/._fiber-cut.pdf", b"garbage")
        zf.writestr(".hidden/secret.pdf", pdf_bytes)
        zf.writestr("../../etc/passwd.pdf", pdf_bytes)
        zf.writestr("notes.txt", b"ignored")

    pdfs, errors = unpack_uploaded_files(
        [
            ("archive.zip", buf.getvalue()),
            ("standalone.pdf", pdf_bytes),
        ]
    )
    assert errors == []
    assert [p.relative_path for p in pdfs] == [
        "Network Operations/Incident Playbooks/fiber-cut.pdf",
        "standalone.pdf",
    ]


def test_unpack_uploaded_files_reports_zip_without_pdfs() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", b"not a pdf")
        zf.writestr("__MACOSX/._doc.pdf", b"mac metadata")

    pdfs, errors = unpack_uploaded_files([("empty_docs.zip", buf.getvalue())])
    assert pdfs == []
    assert errors == [("empty_docs.zip", "ZIP archive contains no valid PDF files.")]


@pytest.mark.asyncio
async def test_extract_markdown_and_empty_pdf_error() -> None:
    pdf_bytes = _make_pdf_bytes("Incident Response Playbook\n\nFollow steps carefully.")
    md, _ = await extract_markdown_from_pdf(pdf_bytes)
    assert "Incident Response Playbook" in md

    blank_pdf = _make_pdf_bytes("")
    with pytest.raises(EmptyPDFTextError, match="No extractable text"):
        await extract_markdown_from_pdf(blank_pdf)


def test_derive_title_summary_and_content_hash() -> None:
    md = "# Fiber Cut SOP\n\nFirst paragraph explaining how to isolate a fiber break in core rings.\n\n## Details\nMore text."
    assert derive_title(md, "Fallback Meta", "file_name.pdf") == "Fiber Cut SOP"
    assert (
        derive_title("No heading body", "Meta Title", "file_name.pdf") == "Meta Title"
    )
    assert derive_title("No heading body", None, "fiber_cut-sop.pdf") == "Fiber Cut Sop"
    summary = derive_summary(md, max_chars=200)
    assert summary is not None
    assert summary.startswith("First paragraph explaining")
    assert len(compute_content_hash("Fiber Cut SOP", md)) == 64


@pytest.mark.asyncio
async def test_process_single_ingestion_job_folder_path_and_duplicate() -> None:
    org_id = uuid4()
    cat_id = uuid4()
    user_id = uuid4()
    job_id = uuid4()
    pdf_bytes = _make_pdf_bytes("# Fiber SOP\n\nRestore ring connectivity immediately.")

    # 1. Duplicate file_hash -> skipped_duplicate
    mock_dup_db = AsyncMock()
    pending_res = MagicMock()
    pending_res.first.return_value = ("pending",)
    dup_res = MagicMock()
    dup_res.first.return_value = (uuid4(),)
    mock_dup_db.execute.side_effect = [MagicMock(), pending_res, dup_res, MagicMock()]

    @asynccontextmanager
    async def _dup_factory() -> AsyncMock:
        yield mock_dup_db

    import asyncio

    await process_single_ingestion_job(
        db_factory=_dup_factory,
        tenant_schema="tenant_cbe",
        job_id=job_id,
        filename="fiber-cut.pdf",
        relative_path="Network Operations/Incident Playbooks/fiber-cut.pdf",
        raw_bytes=pdf_bytes,
        uploaded_by=user_id,
        semaphore=asyncio.Semaphore(3),
    )
    assert "skipped_duplicate" in str(mock_dup_db.execute.call_args_list[-1].args[0])

    # 2. Fresh PDF -> extracts markdown, resolves Tier 1 folder_path, creates draft
    mock_db = AsyncMock()
    no_dup = MagicMock()
    no_dup.first.return_value = None
    slug_free = MagicMock()
    slug_free.first.return_value = None
    org_rows = MagicMock()
    org_rows.all.return_value = [(org_id, "Network Operations", None)]
    cat_rows = MagicMock()
    cat_rows.all.return_value = []
    existing_cat = MagicMock()
    existing_cat.first.return_value = (cat_id,)
    mock_db.execute.side_effect = [
        MagicMock(),  # SET search_path
        pending_res,  # idempotency status check
        no_dup,  # duplicate check
        MagicMock(),  # status=processing
        slug_free,  # unique article slug
        org_rows,  # organisation_units
        cat_rows,  # categories
        existing_cat,  # find_or_create_category
        MagicMock(),  # INSERT articles
        MagicMock(),  # INSERT article_versions
        MagicMock(),  # UPDATE ingestion_jobs ready_for_review
    ]

    @asynccontextmanager
    async def _ok_factory() -> AsyncMock:
        yield mock_db

    await process_single_ingestion_job(
        db_factory=_ok_factory,
        tenant_schema="tenant_cbe",
        job_id=job_id,
        filename="fiber-cut.pdf",
        relative_path="Network Operations/Incident Playbooks/fiber-cut.pdf",
        raw_bytes=pdf_bytes,
        uploaded_by=user_id,
        semaphore=asyncio.Semaphore(3),
    )
    last_update_params = mock_db.execute.call_args_list[-1].args[1]
    assert last_update_params["org_unit_id"] == org_id
    assert last_update_params["category_id"] == cat_id
    assert last_update_params["source"] == "folder_path"
    assert last_update_params["confidence"] == Decimal("1.00")


def test_chunk_markdown_splits_headings_and_overlaps() -> None:
    body = " ".join(f"word{i}" for i in range(600))
    md = f"# Intro\n\nShort intro.\n\n## Section A\n\n{body}"
    chunks = chunk_markdown(md, title="Doc", target_words=450, overlap_words=75)
    assert len(chunks) == 3
    assert chunks[0].heading == "Intro"
    assert chunks[1].heading == "Section A"
    assert chunks[2].heading == "Section A"


@pytest.mark.asyncio
async def test_index_article_version_replaces_chunks_atomically() -> None:
    article_id = uuid4()
    version_id = uuid4()
    mock_db = AsyncMock()
    ver_res = MagicMock()
    ver_res.first.return_value = ("Fiber SOP", "# Intro\n\nHello world.", "fiber.pdf")
    mock_db.execute.side_effect = [
        MagicMock(),  # SET search_path
        ver_res,  # SELECT article_versions
        MagicMock(),  # DELETE article_chunks
        MagicMock(),  # INSERT article_chunks
    ]

    fake_vec = [0.01] * 768
    count = await index_article_version(
        db=mock_db,
        tenant_schema="tenant_cbe",
        article_id=article_id,
        article_version_id=version_id,
        embedder=AsyncMock(return_value=[fake_vec]),
    )

    assert count == 1
    assert "DELETE FROM article_chunks" in str(
        mock_db.execute.call_args_list[2].args[0]
    )
    assert "INSERT INTO article_chunks" in str(
        mock_db.execute.call_args_list[3].args[0]
    )
    mock_db.commit.assert_awaited_once()


def test_admin_ingestion_endpoints_upload_poll_patch_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "INGESTION_STAGING_DIR", str(tmp_path))
    user_id = uuid4()
    org_id = uuid4()
    cat_id = uuid4()
    article_id = uuid4()
    version_id = uuid4()
    job_id = uuid4()
    now = datetime.now(UTC)

    admin_user = CurrentUserContext(
        user_id=user_id,
        email="admin@cbe.et",
        name="Admin",
        role_name="admin",
        organisation_unit_id=org_id,
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )

    mock_session = AsyncMock()
    mock_arq = AsyncMock()
    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )
    app.dependency_overrides[get_arq_redis] = lambda: mock_arq

    try:
        client = TestClient(app)

        # 1. Upload PDF (202 Accepted) -> stages file & enqueues extract_ingestion_batch
        pdf_bytes = _make_pdf_bytes("SOP content")
        upload_resp = client.post(
            "/api/v1/admin/ingestion/upload",
            files=[("files", ("sop.pdf", pdf_bytes, "application/pdf"))],
        )
        assert upload_resp.status_code == 202
        upload_data = upload_resp.json()
        batch_id = upload_data["batch_id"]
        assert len(upload_data["jobs"]) == 1
        assert upload_data["jobs"][0]["status"] == "pending"
        assert upload_data["jobs"][0]["file_hash"] == compute_sha256(pdf_bytes)
        mock_arq.enqueue_job.assert_awaited_once()
        enq_args, enq_kwargs = mock_arq.enqueue_job.call_args
        assert enq_args[0] == "extract_ingestion_batch"
        assert enq_kwargs["tenant_schema"] == "tenant_cbe"
        staged_file = Path(enq_kwargs["items"][0]["staged_path"])
        assert staged_file.exists()
        assert staged_file.read_bytes() == pdf_bytes

        # 2. Poll batch status
        batch_row = MagicMock()
        batch_row.id = job_id
        batch_row.batch_id = batch_id
        batch_row.filename = "sop.pdf"
        batch_row.relative_path = "sop.pdf"
        batch_row.file_hash = compute_sha256(pdf_bytes)
        batch_row.status = "ready_for_review"
        batch_row.article_id = article_id
        batch_row.article_version_id = version_id
        batch_row.title = "SOP"
        batch_row.summary = "Summary"
        batch_row.resolved_org_unit_id = org_id
        batch_row.org_unit_name = "Network Operations"
        batch_row.resolved_category_id = cat_id
        batch_row.category_name = "General"
        batch_row.classification_source = "fallback"
        batch_row.classification_confidence = Decimal("0.00")
        batch_row.chunk_count = 0
        batch_row.error_message = None
        batch_row.created_at = now
        batch_row.updated_at = now

        batch_res = MagicMock()
        batch_res.all.return_value = [batch_row]
        mock_session.execute.side_effect = [batch_res]

        poll_resp = client.get(f"/api/v1/admin/ingestion/batches/{batch_id}")
        assert poll_resp.status_code == 200
        assert poll_resp.json()["counts"]["ready_for_review"] == 1
        assert (
            poll_resp.json()["jobs"][0]["resolved_org_unit_name"]
            == "Network Operations"
        )

        # 3. Publish batch
        pub_row = MagicMock()
        pub_row.id = job_id
        pub_row.article_id = article_id
        pub_row.article_version_id = version_id
        pub_res = MagicMock()
        pub_res.all.return_value = [pub_row]
        mock_session.execute.side_effect = [
            pub_res,
            MagicMock(),
        ]
        mock_arq.enqueue_job.reset_mock()
        pub_resp = client.post(f"/api/v1/admin/ingestion/batches/{batch_id}/publish")
        assert pub_resp.status_code == 200
        assert pub_resp.json()["queued_count"] == 1
        pub_sql = str(mock_session.execute.call_args_list[-2].args[0])
        assert "'failed'" in pub_sql
        mock_arq.enqueue_job.assert_awaited_once()
        pub_args, pub_kwargs = mock_arq.enqueue_job.call_args
        assert pub_args[0] == "index_ingestion_batch"
        assert pub_kwargs["tenant_schema"] == "tenant_cbe"
        assert pub_kwargs["published_by"] == str(admin_user.user_id)
        assert pub_kwargs["items"] == [
            {
                "job_id": str(job_id),
                "article_id": str(article_id),
                "article_version_id": str(version_id),
            }
        ]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_arq_worker_extract_and_index_tasks_are_idempotent_and_clean_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.workers.ingestion_worker import (
        extract_ingestion_batch,
        index_ingestion_batch,
    )

    monkeypatch.setattr(settings, "INGESTION_STAGING_DIR", str(tmp_path))
    batch_id = str(uuid4())
    job_id = uuid4()
    article_id = uuid4()
    version_id = uuid4()
    batch_dir = tmp_path / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    staged_file = batch_dir / f"{job_id}.pdf"
    staged_file.write_bytes(_make_pdf_bytes("Worker test"))

    mock_process = AsyncMock()
    with patch(
        "app.workers.ingestion_worker.process_single_ingestion_job", new=mock_process
    ):
        res = await extract_ingestion_batch(
            {},
            tenant_schema="tenant_cbe",
            batch_id=batch_id,
            uploaded_by=str(uuid4()),
            items=[
                {
                    "job_id": str(job_id),
                    "filename": "doc.pdf",
                    "relative_path": "doc.pdf",
                    "staged_path": str(staged_file),
                }
            ],
        )
    assert res["processed"] == 1
    mock_process.assert_awaited_once()
    assert not staged_file.exists()
    assert not batch_dir.exists()

    # index_ingestion_batch: skips idempotently if status == 'published'
    mock_db = AsyncMock()
    pub_status_res = MagicMock()
    pub_status_res.first.return_value = ("published",)
    mock_db.execute.side_effect = [MagicMock(), pub_status_res]

    @asynccontextmanager
    async def _factory() -> AsyncMock:
        yield mock_db

    mock_index = AsyncMock()
    with (
        patch("app.workers.ingestion_worker.session_factory", new=_factory),
        patch("app.workers.ingestion_worker.index_article_version", new=mock_index),
    ):
        idx_res = await index_ingestion_batch(
            {},
            tenant_schema="tenant_cbe",
            items=[
                {
                    "job_id": str(job_id),
                    "article_id": str(article_id),
                    "article_version_id": str(version_id),
                }
            ],
        )
    assert idx_res == {"indexed": 1}
    mock_index.assert_not_awaited()


@pytest.mark.asyncio
async def test_index_ingestion_batch_rolls_back_and_reverts_on_failure() -> None:
    from app.workers.ingestion_worker import index_ingestion_batch

    job_id = uuid4()
    article_id = uuid4()
    version_id = uuid4()

    mock_db = AsyncMock()
    failed_status_res = MagicMock()
    failed_status_res.first.return_value = ("indexing",)
    mock_db.execute.side_effect = [
        MagicMock(),  # SET search_path
        failed_status_res,  # SELECT status
        MagicMock(),  # SET search_path (except)
        MagicMock(),  # DELETE FROM article_chunks
        MagicMock(),  # UPDATE article_versions -> draft
        MagicMock(),  # UPDATE articles -> draft
        MagicMock(),  # UPDATE ingestion_jobs -> failed
    ]

    @asynccontextmanager
    async def _factory() -> AsyncMock:
        yield mock_db

    with (
        patch("app.workers.ingestion_worker.session_factory", new=_factory),
        patch(
            "app.workers.ingestion_worker.index_article_version",
            new=AsyncMock(side_effect=RuntimeError("embedder 401")),
        ),
    ):
        res = await index_ingestion_batch(
            {},
            tenant_schema="tenant_cbe",
            published_by=str(uuid4()),
            items=[
                {
                    "job_id": str(job_id),
                    "article_id": str(article_id),
                    "article_version_id": str(version_id),
                }
            ],
        )

    assert res == {"indexed": 1}
    mock_db.rollback.assert_awaited_once()
    mock_db.commit.assert_awaited_once()
    executed_sql = "\n".join(str(c.args[0]) for c in mock_db.execute.call_args_list)
    assert "DELETE FROM article_chunks" in executed_sql
    assert "UPDATE article_versions" in executed_sql
    assert "SET status = 'draft'" in executed_sql
    assert "UPDATE articles" in executed_sql
    assert "SET status = 'failed'" in executed_sql


def test_delete_all_ingestion_data_clears_everything_and_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "INGESTION_STAGING_DIR", str(tmp_path))
    batch_id = uuid4()
    staged_dir = tmp_path / str(batch_id)
    staged_dir.mkdir(parents=True, exist_ok=True)
    (staged_dir / "doc.pdf").write_bytes(b"pdf")

    admin_user = CurrentUserContext(
        user_id=uuid4(),
        email="admin@cbe.et",
        name="Admin",
        role_name="admin",
        organisation_unit_id=uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset({p.value for p in Permission}),
    )

    mock_session = AsyncMock()
    chunks_res = MagicMock()
    chunks_res.all.return_value = [(uuid4(),), (uuid4(),)]
    jobs_res = MagicMock()
    jobs_res.all.return_value = [(batch_id,)]
    versions_res = MagicMock()
    versions_res.all.return_value = [(uuid4(),)]
    articles_res = MagicMock()
    articles_res.all.return_value = [(uuid4(),)]
    cats_res = MagicMock()
    cats_res.all.return_value = [(uuid4(),)]

    mock_session.execute.side_effect = [
        chunks_res,
        jobs_res,
        MagicMock(),  # UPDATE articles SET published_version_id = NULL
        versions_res,
        articles_res,
        cats_res,
    ]

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )
    try:
        client = TestClient(app)
        resp = client.delete("/api/v1/admin/ingestion?delete_categories=true")
        assert resp.status_code == 200
        assert resp.json() == {
            "deleted_chunks": 2,
            "deleted_versions": 1,
            "deleted_articles": 1,
            "deleted_jobs": 1,
            "deleted_categories": 1,
        }
        assert not staged_dir.exists()
    finally:
        app.dependency_overrides.clear()
