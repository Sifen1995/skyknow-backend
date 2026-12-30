from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.modules.knowledge_base.domain.enums import FeedbackReasonTag, FeedbackStatus


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    slug: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    parent_id: UUID | None = None
    organisation_unit_id: UUID

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Category name must not be blank.")
        return cleaned


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    slug: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    parent_id: UUID | None = None
    organisation_unit_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Category name must not be blank.")
        return cleaned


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


class ArticleCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    summary: str | None = None
    content: str = Field(min_length=1)
    organisation_unit_id: UUID
    category_id: UUID
    change_note: str | None = None

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Article title must not be blank.")
        return cleaned


class ArticleUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    summary: str | None = None
    content: str | None = Field(default=None, min_length=1)
    organisation_unit_id: UUID | None = None
    category_id: UUID | None = None
    change_note: str | None = None

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Article title must not be blank.")
        return cleaned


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


class ApproveArticleRequest(BaseModel):
    review_note: str | None = Field(default=None, max_length=2000)


class RejectArticleRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Rejection reason must not be blank.")
        return cleaned


class PublishArticleRequest(BaseModel):
    version_id: UUID | None = None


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


class PatchIngestionJobRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    summary: str | None = None
    organisation_unit_id: UUID | None = None
    category_id: UUID | None = None
    category_name: str | None = Field(default=None, min_length=1, max_length=150)


class PublishBatchRequest(BaseModel):
    job_ids: list[UUID] | None = None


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


class ArticleFeedbackCreate(BaseModel):
    is_helpful: bool
    reason_tag: FeedbackReasonTag | None = None
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("comment")
    @classmethod
    def _strip_comment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ArticleFeedbackUpdate(BaseModel):
    status: Literal["resolved", "dismissed"]
    resolved_in_version_id: UUID | None = None


__all__ = [
    "ArticleFeedbackCreate",
    "ArticleFeedbackUpdate",
    "FeedbackReasonTag",
    "FeedbackStatus",
]
