# Admin Bulk PDF/ZIP Ingestion & Batch Publish Pipeline

This document explains the implementation of SkyKnow's multi-tenant **Admin Bulk PDF/ZIP Ingestion & Batch Publish Pipeline** in `app/modules/knowledge_base/`.

---

## 1. Dependencies & 768-Dimension Vector Setup
- **PDF Extraction:** Added `pymupdf4llm` (which bundles `pymupdf`) in [`pyproject.toml`](../pyproject.toml) / `uv.lock`.
- **Configuration:** Added `OLLAMA_BASE_URL` and `OLLAMA_EMBEDDING_MODEL` (`nomic-embed-text`) defaults in [`app/config.py`](../app/config.py), alongside existing Gemini (`GEMINI_API_KEY`, `GEMINI_EMBEDDING_MODEL`) and OpenAI (`OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL`) settings.
- **Database Schema:**
  - [`0006_article_versions_and_ingestion_jobs.py`](../migrations/tenant_migrations/versions/0006_article_versions_and_ingestion_jobs.py) adds `article_versions`, `articles.published_version_id`, `articles.source_file_hash`, and `ingestion_jobs`.
  - [`0007_article_chunks.py`](../migrations/tenant_migrations/versions/0007_article_chunks.py) creates `article_chunks` with `embedding vector(768)` and an HNSW cosine index (`vector_cosine_ops`).
  - [`ddl_templates.py`](../app/modules/tenants/infrastructure/ddl_templates.py) includes all tables so newly provisioned tenants receive them automatically.

---

## 2. Markdown Extraction & 3-Tier Auto-Classification
Implemented in [`app/modules/knowledge_base/services/ingestion_service.py`](../app/modules/knowledge_base/services/ingestion_service.py):

1. **Archive & File Unpacking (`unpack_uploaded_files`):**
   - Accepts `.pdf` and `.zip` uploads with zero required form fields.
   - Unpacks `.zip` archives in memory, rejecting path traversal (`..` or absolute paths — Zip Slip protection), skipping `__MACOSX` and hidden (`.`) entries, and filtering to `.pdf` files while preserving `relative_path`.
   - Computes SHA-256 `file_hash` on raw PDF bytes and skips duplicates (`status = 'skipped_duplicate'`) if `articles.source_file_hash` already exists in the active tenant schema.
2. **PDF-to-Markdown Extraction (`extract_markdown_from_pdf`):**
   - Uses `pymupdf4llm.to_markdown()` in `asyncio.to_thread()`.
   - Empty/image-only PDFs fail cleanly with `status = 'failed'` and `error_message = "No extractable text found in PDF."`.
   - Auto-derives `title` (first `#` H1 heading → PDF metadata `title` → cleaned filename), `summary` (first non-heading paragraph, ~200 chars), unique `slug`, and SHA-256 `content_hash`.
3. **3-Tier Org Unit & Category Resolution (`classify_document`):**
   - **Tier 1 (`folder_path`, confidence `1.00`):** Matches directory names in `relative_path` case-insensitively against `organisation_units.name` (or existing `categories.name`) and finds/creates the target category under that org unit.
   - **Tier 2 (`llm`, confidence `0.00–1.00`):** Calls the injected `llm_classifier` port (`classify_document_with_llm` in [`app/ai_gateway/classifier.py`](../app/ai_gateway/classifier.py)), which sends the tenant's org units, categories, document `title`, and first ~500 words to Gemini (`GEMINI_CHAT_MODEL`, default `gemini-3.5-flash-lite`) or OpenAI (`AI_DEFAULT_MODEL`) requesting structured JSON (`organisation_unit_id`, `category_name`, `confidence`).
   - **Tier 3 (`fallback`, confidence `0.00`):** Assigns to the tenant's root `organisation_unit` (`parent_id IS NULL`) and finds/creates a `"General"` category.
4. **Draft Persistence (`process_single_ingestion_job`):**
   - Inserts draft rows into `articles` and `article_versions` (`version_number = 1`) and updates `ingestion_jobs` to `ready_for_review`.

---

## 3. Heading-Aware Markdown Chunker & Atomic Vector Indexer
Implemented in [`app/modules/knowledge_base/services/rag_indexer.py`](../app/modules/knowledge_base/services/rag_indexer.py) and [`app/ai_gateway/embeddings.py`](../app/ai_gateway/embeddings.py):

- **`chunk_markdown`:** Splits Markdown on `#` / `##` / `###` headings first, then chunks sections into ~450-word (~600-token) segments with ~75-word (~100-token) overlap.
- **`generate_embeddings_768` (`app/ai_gateway/embeddings.py`):** Generates L2-normalized 768-dimension embeddings in batches of 50 across Gemini (`output_dimensionality=768`), Ollama (`/api/embed`), or `OpenAIEmbeddingClient(dims=768)`.
- **`index_article_version`:** Accepts an injected `embedder` callback (wired to `generate_embeddings_768` in `app/workers/worker.py`), and inside a single transaction on the tenant schema, deletes existing `article_chunks` for `article_id` and bulk-inserts the new chunks with `{"heading": ..., "source_filename": ...}` metadata and `vector(768)` embeddings.

---

## 4. Admin Batch Ingestion Endpoints & Arq Background Workers
Implemented in [`app/modules/knowledge_base/routers/admin_ingestion.py`](../app/modules/knowledge_base/routers/admin_ingestion.py) and [`app/workers/worker.py`](../app/workers/worker.py), and mounted in [`app/main.py`](../app/main.py):

- **Shared Staging & Arq Pool:**
  - `docker-compose.yml` mounts `./assets:/var/www/skyknow/assets` on both `api` and `skyknow_worker`. Uploaded PDFs are staged in `INGESTION_STAGING_DIR` (`/var/www/skyknow/assets/ingestion_staging/{batch_id}/{job_id}.pdf`) and deleted by `extract_ingestion_batch` after processing.
  - `app/main.py` initializes and closes the global `ArqRedis` pool (`init_arq_pool` / `close_arq_pool`) via FastAPI lifespan, injected with `get_arq_redis`.
- **Idempotent Arq Tasks (`WorkerSettings`):**
  - `extract_ingestion_batch`: Sets `search_path`, skips jobs already in terminal/post-draft states, runs `process_single_ingestion_job(..., llm_classifier=classify_document_with_llm)` with `asyncio.Semaphore(3)`, and cleans up staged files.
  - `index_ingestion_batch`: Sets `search_path`, skips jobs already `'published'`, atomically replaces `article_chunks` via `index_article_version(..., embedder=generate_embeddings_768)`, and updates `ingestion_jobs` to `'published'` or `'failed'`.

| Method & Path | Permission | Purpose |
| :--- | :--- | :--- |
| `POST /api/v1/admin/ingestion/upload` | `article:create` | Unpacks PDFs/ZIPs, stages PDFs, inserts `pending` jobs, enqueues `extract_ingestion_batch` on Arq, returns `202 Accepted`. |
| `GET /api/v1/admin/ingestion/batches/{batch_id}` | `article:create` | Returns aggregate status counts and Review Grid rows joined with `articles`, `organisation_units`, and `categories`. |
| `PATCH /api/v1/admin/ingestion/jobs/{job_id}` | `article:create` | Applies inline Review Grid edits (`title`, `summary`, `organisation_unit_id`, `category_id`/`category_name`), recomputes `content_hash`, sets `classification_source = 'manual'`. |
| `POST /api/v1/admin/ingestion/batches/{batch_id}/publish` | `article:publish` | Marks selected (or all `ready_for_review`) drafts as `published`, sets `ingestion_jobs.status = 'indexing'`, and enqueues `index_ingestion_batch` on Arq. |

