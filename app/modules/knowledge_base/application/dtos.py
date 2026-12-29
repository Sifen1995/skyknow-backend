from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class CategoryResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    description: str | None = None
    parent_id: UUID | None = None
    organisation_unit_id: UUID
    organisation_unit_name: str | None = None
    organisation_unit_path: str | None = None
    article_count: int = 0
    created_by: UUID | None = None
    created_at: datetime
    updated_at: datetime


class ArticleVersionResponse(BaseModel):
    id: UUID
    article_id: UUID
    version_number: int
    title: str
    summary: str | None = None
    content: str
    content_hash: str
    status: str
    change_note: str | None = None
    created_by: UUID
    created_by_name: str | None = None
    reviewed_by: UUID | None = None
    reviewed_by_name: str | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    published_by: UUID | None = None
    published_by_name: str | None = None
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ArticleListItem(BaseModel):
    id: UUID
    title: str
    slug: str
    summary: str | None = None
    status: str
    category_id: UUID
    category_name: str | None = None
    organisation_unit_id: UUID
    organisation_unit_name: str | None = None
    organisation_unit_path: str | None = None
    author_id: UUID
    author_name: str | None = None
    published_version_id: UUID | None = None
    published_version_number: int | None = None
    latest_version_number: int | None = None
    latest_version_status: str | None = None
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ArticleListResponse(BaseModel):
    items: list[ArticleListItem]
    total: int
    page: int
    page_size: int


class ArticleResponse(BaseModel):
    id: UUID
    title: str
    slug: str
    summary: str | None = None
    content: str
    status: str
    category_id: UUID
    category_name: str | None = None
    organisation_unit_id: UUID
    organisation_unit_name: str | None = None
    organisation_unit_path: str | None = None
    author_id: UUID
    author_name: str | None = None
    published_version_id: UUID | None = None
    published_version_number: int | None = None
    latest_version_id: UUID | None = None
    latest_version_number: int | None = None
    latest_version_status: str | None = None
    active_version: ArticleVersionResponse | None = None
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class PublishArticleResponse(BaseModel):
    article: ArticleResponse
    indexing_queued: bool


class ReviewQueueItem(BaseModel):
    article_id: UUID
    slug: str
    version_id: UUID
    version_number: int
    title: str
    summary: str | None = None
    change_note: str | None = None
    is_update: bool
    published_version_number: int | None = None
    organisation_unit_id: UUID
    organisation_unit_name: str
    organisation_unit_path: str | None = None
    category_id: UUID | None = None
    category_name: str | None = None
    submitted_by_id: UUID
    submitted_by_name: str | None = None
    submitted_at: datetime


class ReviewQueueResponse(BaseModel):
    items: list[ReviewQueueItem]
    total: int
    page: int
    page_size: int


class IngestionJobSummary(BaseModel):
    id: UUID
    batch_id: UUID
    filename: str
    relative_path: str | None = None
    file_hash: str
    status: str
    article_id: UUID | None = None
    article_version_id: UUID | None = None
    title: str | None = None
    summary: str | None = None
    resolved_org_unit_id: UUID | None = None
    resolved_org_unit_name: str | None = None
    resolved_category_id: UUID | None = None
    resolved_category_name: str | None = None
    classification_source: str | None = None
    classification_confidence: float | None = None
    chunk_count: int = 0
    error_message: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class UploadBatchResponse(BaseModel):
    batch_id: UUID
    jobs: list[IngestionJobSummary]


class BatchStatusCounts(BaseModel):
    total: int = 0
    pending: int = 0
    processing: int = 0
    ready_for_review: int = 0
    indexing: int = 0
    published: int = 0
    skipped_duplicate: int = 0
    failed: int = 0


class BatchDetailResponse(BaseModel):
    batch_id: UUID
    counts: BatchStatusCounts
    jobs: list[IngestionJobSummary]


class PublishBatchResponse(BaseModel):
    batch_id: UUID
    queued_count: int
    job_ids: list[UUID]


class DeleteAllIngestionResponse(BaseModel):
    deleted_chunks: int
    deleted_versions: int
    deleted_articles: int
    deleted_jobs: int
    deleted_categories: int


class ArticleFeedbackResponse(BaseModel):
    id: UUID
    article_id: UUID
    article_title: str | None = None
    article_slug: str | None = None
    article_version_id: UUID
    version_number: int | None = None
    organisation_unit_id: UUID | None = None
    organisation_unit_name: str | None = None
    submitted_by: UUID
    submitted_by_name: str | None = None
    is_helpful: bool
    reason_tag: str | None = None
    comment: str | None = None
    status: str
    resolved_by: UUID | None = None
    resolved_by_name: str | None = None
    resolved_in_version_id: UUID | None = None
    resolved_in_version_number: int | None = None
    created_at: datetime
    resolved_at: datetime | None = None


class ArticleFeedbackListResponse(BaseModel):
    items: list[ArticleFeedbackResponse]
    total: int
    page: int
    page_size: int
    helpful_count: int = 0
    unhelpful_count: int = 0
    open_count: int = 0
