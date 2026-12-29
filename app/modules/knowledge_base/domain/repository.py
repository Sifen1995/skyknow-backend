from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

EmbedderFn = Callable[[list[str]], Awaitable[list[list[float]]]]


class DocumentClassifierPort(Protocol):
    """Port for LLM-based org unit + category classification."""

    async def __call__(
        self,
        *,
        title: str,
        content_excerpt: str,
        org_units: list[tuple[UUID, str]],
        categories: list[tuple[UUID, str, UUID]],
    ) -> tuple[UUID, str, Decimal] | None: ...


class CategoryRepository(Protocol):
    """Port for tenant-scoped category persistence."""

    async def list_categories(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        published_only: bool,
        organisation_unit_id: UUID | None = None,
        search: str | None = None,
    ) -> list[Any]: ...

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
    ) -> Any: ...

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
    ) -> Any: ...

    async def delete_category(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        category_id: UUID,
        reassign_to_category_id: UUID | None = None,
    ) -> None: ...


class ArticleRepository(Protocol):
    """Port for tenant-scoped article, version, and workflow persistence."""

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
    ) -> Any: ...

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
    ) -> Any: ...

    async def get_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
        visibility_role: str,
        version_id: UUID | None = None,
    ) -> Any: ...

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
    ) -> Any: ...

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
    ) -> Any: ...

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
    ) -> list[Any]: ...

    async def submit_review(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> Any: ...

    async def approve_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        review_note: str | None,
    ) -> Any: ...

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
    ) -> Any: ...

    async def publish_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        version_id: UUID | None,
    ) -> tuple[Any, bool, str]: ...


class FeedbackRepository(Protocol):
    """Port for tenant-scoped article feedback persistence."""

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
    ) -> Any: ...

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
    ) -> Any: ...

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
    ) -> Any: ...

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
    ) -> Any: ...

    async def unpublish_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> Any: ...
