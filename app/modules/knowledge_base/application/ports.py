from typing import Protocol
from uuid import UUID

from app.modules.knowledge_base.application.dtos import (
    ArticleFeedbackListResponse,
    ArticleFeedbackResponse,
    ArticleListResponse,
    ArticleResponse,
    ArticleVersionResponse,
    BatchDetailResponse,
    CategoryResponse,
    DeleteAllIngestionResponse,
    IngestionJobSummary,
    ReviewQueueResponse,
    UploadBatchResponse,
)


class CategoryRepository(Protocol):
    async def list_categories(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        published_only: bool,
        organisation_unit_id: UUID | None = None,
        search: str | None = None,
    ) -> list[CategoryResponse]: ...

    async def create_category(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        name: str,
        slug: str | None,
        description: str | None,
        parent_id: UUID | None,
        organisation_unit_id: UUID,
    ) -> CategoryResponse: ...

    async def update_category(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        category_id: UUID,
        fields_set: set[str],
        name: str | None,
        slug: str | None,
        description: str | None,
        parent_id: UUID | None,
        organisation_unit_id: UUID | None,
    ) -> CategoryResponse: ...

    async def delete_category(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        category_id: UUID,
        reassign_to_category_id: UUID | None = None,
    ) -> None: ...


class ArticleRepository(Protocol):
    async def list_articles(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        visibility_role: str,
        page: int,
        page_size: int,
        organisation_unit_id: UUID | None = None,
        category_id: UUID | None = None,
        article_status: str | None = None,
        version_status: str | None = None,
        search: str | None = None,
        created_by_me: bool = False,
    ) -> ArticleListResponse: ...

    async def list_review_queue(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        organisation_unit_id: UUID | None = None,
        category_id: UUID | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> ReviewQueueResponse: ...

    async def get_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
        visibility_role: str,
        version_id: UUID | None = None,
    ) -> ArticleResponse: ...

    async def create_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        title: str,
        summary: str | None,
        content: str,
        organisation_unit_id: UUID,
        category_id: UUID,
        change_note: str | None,
    ) -> ArticleResponse: ...

    async def update_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        can_edit_any: bool,
        article_id: UUID,
        fields_set: set[str],
        title: str | None,
        summary: str | None,
        content: str | None,
        organisation_unit_id: UUID | None,
        category_id: UUID | None,
        change_note: str | None,
    ) -> ArticleResponse: ...

    async def delete_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> None: ...

    async def list_versions(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> list[ArticleVersionResponse]: ...

    async def submit_review(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> ArticleResponse: ...

    async def approve_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        review_note: str | None,
    ) -> ArticleResponse: ...

    async def reject_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        reason: str,
        can_review: bool,
        can_publish: bool,
    ) -> ArticleResponse: ...

    async def publish_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        version_id: UUID | None,
    ) -> tuple[ArticleResponse, bool, str]: ...

    async def unpublish_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> ArticleResponse: ...


class IngestionRepository(Protocol):
    async def create_upload_batch(
        self,
        *,
        raw_uploads: list[tuple[str, bytes]],
        uploaded_by: UUID,
        staging_dir: str,
    ) -> tuple[UploadBatchResponse, list[dict[str, str]]]: ...

    async def get_batch_detail(self, batch_id: UUID) -> BatchDetailResponse: ...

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
    ) -> IngestionJobSummary: ...

    async def queue_batch_publish(
        self,
        *,
        batch_id: UUID,
        job_ids_filter: list[UUID] | None,
    ) -> tuple[list[UUID], list[dict[str, str]]]: ...

    async def delete_all_ingestion_data(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        delete_categories: bool,
        staging_dir: str,
    ) -> DeleteAllIngestionResponse: ...


class FeedbackRepository(Protocol):
    async def submit_feedback(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        is_helpful: bool,
        reason_tag: str | None = None,
        comment: str | None = None,
    ) -> ArticleFeedbackResponse: ...

    async def list_article_feedback(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
        feedback_status: str | None = None,
        is_helpful: bool | None = None,
        reason_tag: str | None = None,
        version_id: UUID | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> ArticleFeedbackListResponse: ...

    async def list_feedback_inbox(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        feedback_status: str | None = "open",
        reason_tag: str | None = None,
        organisation_unit_id: UUID | None = None,
        authored_by_me: bool = True,
        page: int = 1,
        page_size: int = 20,
    ) -> ArticleFeedbackListResponse: ...

    async def update_feedback_status(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        feedback_id: UUID,
        status: str,
        resolved_in_version_id: UUID | None = None,
    ) -> ArticleFeedbackResponse: ...
