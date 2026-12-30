from collections.abc import Callable
from typing import Annotated, Any, NoReturn
from uuid import UUID

from arq.connections import ArqRedis
from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from app.composition.audit import record_audit_event
from app.composition.identity import (
    TenantContext,
    get_current_user,
    get_tenant_context,
    require_permission,
)
from app.composition.knowledge_base import (
    get_article_repository,
    get_category_repository,
    get_feedback_repository,
    get_ingestion_repository,
)
from app.composition.redis import get_arq_redis
from app.config import settings
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import Permission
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
    PublishArticleResponse,
    PublishBatchResponse,
    ReviewQueueResponse,
    UploadBatchResponse,
)
from app.modules.knowledge_base.application.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    KnowledgeBaseError,
    NotFoundError,
)
from app.modules.knowledge_base.application.ports import (
    ArticleRepository,
    CategoryRepository,
    FeedbackRepository,
    IngestionRepository,
)
from app.modules.knowledge_base.interface.schemas import (
    ApproveArticleRequest,
    ArticleCreate,
    ArticleFeedbackCreate,
    ArticleFeedbackUpdate,
    ArticleUpdate,
    CategoryCreate,
    CategoryUpdate,
    FeedbackReasonTag,
    FeedbackStatus,
    PatchIngestionJobRequest,
    PublishArticleRequest,
    PublishBatchRequest,
    RejectArticleRequest,
)

categories_router = APIRouter(prefix="/categories", tags=["Categories"])
articles_router = APIRouter(prefix="/articles", tags=["Articles"])
admin_ingestion_router = APIRouter(
    prefix="/admin/ingestion", tags=["Admin Knowledge Ingestion"]
)

_AUTHOR_PERMISSIONS: frozenset[str] = frozenset(
    {
        Permission.ARTICLE_CREATE.value,
        Permission.ARTICLE_EDIT.value,
        Permission.ARTICLE_DELETE.value,
    }
)
_EDITOR_PERMISSIONS: frozenset[str] = _AUTHOR_PERMISSIONS | frozenset(
    {Permission.ARTICLE_REVIEW.value, Permission.ARTICLE_PUBLISH.value}
)


def _get_visibility_role(current_user: CurrentUserContext) -> str:
    perms = set(current_user.permissions)
    if _AUTHOR_PERMISSIONS & perms:
        return "author"
    if Permission.ARTICLE_REVIEW.value in perms:
        return "reviewer"
    if Permission.ARTICLE_PUBLISH.value in perms:
        return "publisher"
    return "viewer"


def _require_any_permission(*permissions: Permission) -> Callable[..., Any]:
    required_codes = {p.value for p in permissions}

    async def _dependency(
        current_user: Annotated[CurrentUserContext, Depends(get_current_user)],
    ) -> CurrentUserContext:
        if current_user.onboarding_required:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Complete department onboarding before accessing this resource.",
            )
        if not (required_codes & set(current_user.permissions)):
            joined = ", ".join(sorted(required_codes))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission (one of: {joined}).",
            )
        return current_user

    return _dependency


def _raise_http_error(exc: KnowledgeBaseError) -> NoReturn:
    if isinstance(exc, NotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, ConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    if isinstance(exc, ForbiddenError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, BadRequestError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    ) from exc


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


@categories_router.get(
    "", response_model=list[CategoryResponse], summary="List Categories"
)
async def list_categories(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_READ))
    ],
    repo: Annotated[CategoryRepository, Depends(get_category_repository)],
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
) -> list[CategoryResponse]:
    published_only = not bool(_EDITOR_PERMISSIONS & set(current_user.permissions))
    try:
        return await repo.list_categories(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            published_only=published_only,
            organisation_unit_id=organisation_unit_id,
            search=search,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@categories_router.post(
    "",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Category",
)
async def create_category(
    payload: CategoryCreate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.CATEGORY_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[CategoryRepository, Depends(get_category_repository)],
) -> CategoryResponse:
    try:
        category = await repo.create_category(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            name=payload.name,
            slug=payload.slug,
            description=payload.description,
            parent_id=payload.parent_id,
            organisation_unit_id=payload.organisation_unit_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="category.created",
        resource_type="category",
        resource_id=category.id,
        organisation_unit_id=category.organisation_unit_id,
        details={"name": category.name, "slug": category.slug},
        commit=True,
    )
    return category


@categories_router.patch(
    "/{category_id}", response_model=CategoryResponse, summary="Update Category"
)
async def update_category(
    category_id: UUID,
    payload: CategoryUpdate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.CATEGORY_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[CategoryRepository, Depends(get_category_repository)],
) -> CategoryResponse:
    try:
        category = await repo.update_category(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            category_id=category_id,
            fields_set=payload.model_fields_set,
            name=payload.name,
            slug=payload.slug,
            description=payload.description,
            parent_id=payload.parent_id,
            organisation_unit_id=payload.organisation_unit_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="category.updated",
        resource_type="category",
        resource_id=category.id,
        organisation_unit_id=category.organisation_unit_id,
        details={
            "name": category.name,
            "fields_updated": sorted(payload.model_fields_set),
        },
        commit=True,
    )
    return category


@categories_router.delete(
    "/{category_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Category",
)
async def delete_category(
    category_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.CATEGORY_MANAGE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[CategoryRepository, Depends(get_category_repository)],
    reassign_to_category_id: Annotated[UUID | None, Query()] = None,
) -> Response:
    try:
        await repo.delete_category(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            category_id=category_id,
            reassign_to_category_id=reassign_to_category_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="category.deleted",
        resource_type="category",
        resource_id=category_id,
        organisation_unit_id=current_user.organisation_unit_id,
        details={
            "reassign_to_category_id": (
                str(reassign_to_category_id) if reassign_to_category_id else None
            )
        },
        commit=True,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Articles, Review Queue & Governance Workflow
# ---------------------------------------------------------------------------


@articles_router.get(
    "", response_model=ArticleListResponse, summary="List Knowledge Base Articles"
)
async def list_articles(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_READ))
    ],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    article_status: Annotated[str | None, Query(alias="status")] = None,
    version_status: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    created_by_me: Annotated[bool, Query()] = False,
) -> ArticleListResponse:
    try:
        return await repo.list_articles(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            visibility_role=_get_visibility_role(current_user),
            page=page,
            page_size=page_size,
            organisation_unit_id=organisation_unit_id,
            category_id=category_id,
            article_status=article_status,
            version_status=version_status,
            search=search,
            created_by_me=created_by_me,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.get(
    "/feedback",
    response_model=ArticleFeedbackListResponse,
    summary="List Article Feedback Inbox (Author / Department)",
)
async def list_feedback_inbox(
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(
                Permission.ARTICLE_CREATE,
                Permission.ARTICLE_EDIT,
                Permission.ARTICLE_REVIEW,
                Permission.ARTICLE_PUBLISH,
            )
        ),
    ],
    repo: Annotated[FeedbackRepository, Depends(get_feedback_repository)],
    feedback_status: Annotated[
        FeedbackStatus | None, Query(alias="status")
    ] = FeedbackStatus.OPEN,
    reason_tag: Annotated[FeedbackReasonTag | None, Query()] = None,
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    authored_by_me: Annotated[bool, Query()] = True,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ArticleFeedbackListResponse:
    try:
        return await repo.list_feedback_inbox(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            feedback_status=feedback_status.value if feedback_status else None,
            reason_tag=reason_tag.value if reason_tag else None,
            organisation_unit_id=organisation_unit_id,
            authored_by_me=authored_by_me,
            page=page,
            page_size=page_size,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.get(
    "/review-queue",
    response_model=ReviewQueueResponse,
    summary="List Reviewer Queue (Pending Approval)",
)
async def get_review_queue(
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_REVIEW))
    ],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
    organisation_unit_id: Annotated[UUID | None, Query()] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ReviewQueueResponse:
    try:
        return await repo.list_review_queue(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            organisation_unit_id=organisation_unit_id,
            category_id=category_id,
            search=search,
            page=page,
            page_size=page_size,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.get(
    "/{article_id}", response_model=ArticleResponse, summary="Get Article Detail"
)
async def get_article(
    article_id: UUID,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_READ))
    ],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
    version_id: Annotated[UUID | None, Query()] = None,
) -> ArticleResponse:
    try:
        return await repo.get_article(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            article_id=article_id,
            visibility_role=_get_visibility_role(current_user),
            version_id=version_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.post(
    "",
    response_model=ArticleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Draft Article",
)
async def create_article(
    payload: ArticleCreate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_CREATE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> ArticleResponse:
    try:
        article = await repo.create_article(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            title=payload.title,
            summary=payload.summary,
            content=payload.content,
            organisation_unit_id=payload.organisation_unit_id,
            category_id=payload.category_id,
            change_note=payload.change_note,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.created",
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        details={
            "title": article.title,
            "category_id": str(article.category_id),
            "version_number": article.latest_version_number,
        },
        commit=True,
    )
    return article


@articles_router.patch(
    "/{article_id}",
    response_model=ArticleResponse,
    summary="Edit Article (Immutable Versioning & Scoped Move)",
)
async def update_article(
    article_id: UUID,
    payload: ArticleUpdate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(Permission.ARTICLE_EDIT, Permission.ARTICLE_CREATE)
        ),
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> ArticleResponse:
    try:
        article = await repo.update_article(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            can_edit_any=Permission.ARTICLE_EDIT.value in current_user.permissions,
            article_id=article_id,
            fields_set=payload.model_fields_set,
            title=payload.title,
            summary=payload.summary,
            content=payload.content,
            organisation_unit_id=payload.organisation_unit_id,
            category_id=payload.category_id,
            change_note=payload.change_note,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    action = (
        "article.moved"
        if "organisation_unit_id" in payload.model_fields_set
        else "article.updated"
    )
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action=action,
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        details={
            "fields_updated": sorted(payload.model_fields_set),
            "version_number": article.latest_version_number,
        },
        commit=True,
    )
    return article


@articles_router.delete(
    "/{article_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Article & Clear Vector Chunks",
)
async def delete_article(
    article_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_DELETE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> Response:
    try:
        await repo.delete_article(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            article_id=article_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.deleted",
        resource_type="article",
        resource_id=article_id,
        organisation_unit_id=current_user.organisation_unit_id,
        commit=True,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@articles_router.get(
    "/{article_id}/versions",
    response_model=list[ArticleVersionResponse],
    summary="List Article Version History",
)
async def list_article_versions(
    article_id: UUID,
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(
                Permission.ARTICLE_CREATE,
                Permission.ARTICLE_EDIT,
                Permission.ARTICLE_REVIEW,
                Permission.ARTICLE_PUBLISH,
            )
        ),
    ],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> list[ArticleVersionResponse]:
    try:
        return await repo.list_versions(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            article_id=article_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.post(
    "/{article_id}/submit-review",
    response_model=ArticleResponse,
    summary="Submit Latest Draft for Review",
)
async def submit_article_for_review(
    article_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(Permission.ARTICLE_CREATE, Permission.ARTICLE_EDIT)
        ),
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> ArticleResponse:
    try:
        article = await repo.submit_review(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            article_id=article_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.submitted",
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        details={"version_number": article.latest_version_number},
        commit=True,
    )
    return article


@articles_router.post(
    "/{article_id}/approve",
    response_model=ArticleResponse,
    summary="Approve Version In Review",
)
async def approve_article_version(
    article_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_REVIEW))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
    payload: Annotated[ApproveArticleRequest | None, Body()] = None,
) -> ArticleResponse:
    review_note = payload.review_note if payload is not None else None
    try:
        article = await repo.approve_version(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            article_id=article_id,
            review_note=review_note,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.approved",
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        details={
            "version_number": article.latest_version_number,
            "review_note": review_note,
        },
        commit=True,
    )
    return article


@articles_router.post(
    "/{article_id}/reject",
    response_model=ArticleResponse,
    summary="Reject Version In Review or Approved",
)
async def reject_article_version(
    article_id: UUID,
    payload: RejectArticleRequest,
    request: Request,
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(
                Permission.ARTICLE_REVIEW, Permission.ARTICLE_PUBLISH
            )
        ),
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> ArticleResponse:
    try:
        article = await repo.reject_version(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            article_id=article_id,
            reason=payload.reason,
            can_review=Permission.ARTICLE_REVIEW.value in current_user.permissions,
            can_publish=Permission.ARTICLE_PUBLISH.value in current_user.permissions,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.rejected",
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        details={
            "version_number": article.latest_version_number,
            "reason": payload.reason,
        },
        commit=True,
    )
    return article


@articles_router.post(
    "/{article_id}/publish",
    response_model=PublishArticleResponse,
    summary="Publish Approved Article Version & Sync RAG Chunks",
)
async def publish_article(
    article_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_PUBLISH))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
    arq_pool: Annotated[ArqRedis, Depends(get_arq_redis)],
    payload: Annotated[PublishArticleRequest | None, Body()] = None,
) -> PublishArticleResponse:
    try:
        article, needs_reindex, target_vid = await repo.publish_version(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            article_id=article_id,
            version_id=payload.version_id if payload is not None else None,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.published",
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        details={
            "version_id": target_vid,
            "version_number": article.published_version_number,
            "indexing_queued": needs_reindex,
        },
        commit=True,
    )

    if needs_reindex:
        await arq_pool.enqueue_job(
            "index_article",
            tenant_schema=ctx.schema_name,
            article_id=str(article_id),
            article_version_id=target_vid,
        )
    return PublishArticleResponse(article=article, indexing_queued=needs_reindex)


@articles_router.post(
    "/{article_id}/unpublish",
    response_model=ArticleResponse,
    summary="Unpublish Article & Remove RAG Chunks",
)
async def unpublish_article(
    article_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_PUBLISH))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[ArticleRepository, Depends(get_article_repository)],
) -> ArticleResponse:
    try:
        article = await repo.unpublish_article(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            article_id=article_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="article.unpublished",
        resource_type="article",
        resource_id=article.id,
        organisation_unit_id=article.organisation_unit_id,
        commit=True,
    )
    return article


# ---------------------------------------------------------------------------
# Article Feedback
# ---------------------------------------------------------------------------


@articles_router.post(
    "/{article_id}/feedback",
    response_model=ArticleFeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit Feedback on Published Article",
)
async def submit_article_feedback(
    article_id: UUID,
    payload: ArticleFeedbackCreate,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_READ))
    ],
    repo: Annotated[FeedbackRepository, Depends(get_feedback_repository)],
) -> ArticleFeedbackResponse:
    try:
        return await repo.submit_feedback(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            article_id=article_id,
            is_helpful=payload.is_helpful,
            reason_tag=payload.reason_tag.value if payload.reason_tag else None,
            comment=payload.comment,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.get(
    "/{article_id}/feedback",
    response_model=ArticleFeedbackListResponse,
    summary="List Feedback for Specific Article",
)
async def list_article_feedback(
    article_id: UUID,
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(
                Permission.ARTICLE_CREATE,
                Permission.ARTICLE_EDIT,
                Permission.ARTICLE_REVIEW,
                Permission.ARTICLE_PUBLISH,
            )
        ),
    ],
    repo: Annotated[FeedbackRepository, Depends(get_feedback_repository)],
    feedback_status: Annotated[FeedbackStatus | None, Query(alias="status")] = None,
    is_helpful: Annotated[bool | None, Query()] = None,
    reason_tag: Annotated[FeedbackReasonTag | None, Query()] = None,
    version_id: Annotated[UUID | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ArticleFeedbackListResponse:
    try:
        return await repo.list_article_feedback(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            article_id=article_id,
            feedback_status=feedback_status.value if feedback_status else None,
            is_helpful=is_helpful,
            reason_tag=reason_tag.value if reason_tag else None,
            version_id=version_id,
            page=page,
            page_size=page_size,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@articles_router.patch(
    "/{article_id}/feedback/{feedback_id}",
    response_model=ArticleFeedbackResponse,
    summary="Resolve or Dismiss Article Feedback",
)
async def update_article_feedback(
    article_id: UUID,
    feedback_id: UUID,
    payload: ArticleFeedbackUpdate,
    request: Request,
    current_user: Annotated[
        CurrentUserContext,
        Depends(
            _require_any_permission(Permission.ARTICLE_CREATE, Permission.ARTICLE_EDIT)
        ),
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[FeedbackRepository, Depends(get_feedback_repository)],
) -> ArticleFeedbackResponse:
    try:
        feedback = await repo.update_feedback_status(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            user_id=current_user.user_id,
            article_id=article_id,
            feedback_id=feedback_id,
            status=payload.status,
            resolved_in_version_id=payload.resolved_in_version_id,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action=f"article_feedback.{payload.status}",
        resource_type="article_feedback",
        resource_id=feedback_id,
        organisation_unit_id=feedback.organisation_unit_id,
        details={
            "article_id": str(article_id),
            "resolved_in_version_id": (
                str(payload.resolved_in_version_id)
                if payload.resolved_in_version_id
                else None
            ),
        },
        commit=True,
    )
    return feedback


# ---------------------------------------------------------------------------
# Admin Bulk Ingestion
# ---------------------------------------------------------------------------


@admin_ingestion_router.post(
    "/upload",
    response_model=UploadBatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Bulk Upload PDFs or ZIP Archives for Ingestion",
)
async def upload_ingestion_batch(
    request: Request,
    files: Annotated[list[UploadFile], File(...)],
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_CREATE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[IngestionRepository, Depends(get_ingestion_repository)],
    arq_pool: Annotated[ArqRedis, Depends(get_arq_redis)],
) -> UploadBatchResponse:
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one PDF or ZIP file is required.",
        )

    raw_uploads: list[tuple[str, bytes]] = []
    for upload in files:
        raw_uploads.append((upload.filename or "document.pdf", await upload.read()))

    try:
        response, work_items = await repo.create_upload_batch(
            raw_uploads=raw_uploads,
            uploaded_by=current_user.user_id,
            staging_dir=settings.INGESTION_STAGING_DIR,
        )
    except BadRequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)

    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="ingestion.uploaded",
        resource_type="ingestion_job",
        resource_id=response.batch_id,
        organisation_unit_id=current_user.organisation_unit_id,
        details={
            "batch_id": str(response.batch_id),
            "job_count": len(response.jobs),
            "queued_count": len(work_items),
        },
        commit=True,
    )

    if work_items:
        await arq_pool.enqueue_job(
            "extract_ingestion_batch",
            tenant_schema=ctx.schema_name,
            batch_id=str(response.batch_id),
            uploaded_by=str(current_user.user_id),
            items=work_items,
        )
    return response


@admin_ingestion_router.get(
    "/batches/{batch_id}",
    response_model=BatchDetailResponse,
    summary="Get Ingestion Batch Status & Review Grid Rows",
)
async def get_ingestion_batch(
    batch_id: UUID,
    _current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_CREATE))
    ],
    repo: Annotated[IngestionRepository, Depends(get_ingestion_repository)],
) -> BatchDetailResponse:
    try:
        return await repo.get_batch_detail(batch_id)
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)


@admin_ingestion_router.patch(
    "/jobs/{job_id}",
    response_model=IngestionJobSummary,
    summary="Update Draft Metadata & Classification for an Ingestion Job",
)
async def patch_ingestion_job(
    job_id: UUID,
    payload: PatchIngestionJobRequest,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_CREATE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[IngestionRepository, Depends(get_ingestion_repository)],
) -> IngestionJobSummary:
    try:
        job = await repo.patch_job(
            job_id=job_id,
            user_id=current_user.user_id,
            title=payload.title,
            summary=payload.summary,
            organisation_unit_id=payload.organisation_unit_id,
            category_id=payload.category_id,
            category_name=payload.category_name,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="ingestion.job_updated",
        resource_type="ingestion_job",
        resource_id=job_id,
        organisation_unit_id=job.resolved_org_unit_id,
        details={
            "title": job.title,
            "category_id": str(job.resolved_category_id)
            if job.resolved_category_id
            else None,
        },
        commit=True,
    )
    return job


@admin_ingestion_router.post(
    "/batches/{batch_id}/publish",
    response_model=PublishBatchResponse,
    summary="Batch Publish Ready Drafts & Trigger Vector Indexing",
)
async def publish_ingestion_batch(
    batch_id: UUID,
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_PUBLISH))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[IngestionRepository, Depends(get_ingestion_repository)],
    arq_pool: Annotated[ArqRedis, Depends(get_arq_redis)],
    payload: Annotated[PublishBatchRequest | None, Body()] = None,
) -> PublishBatchResponse:
    selected_job_ids, index_items = await repo.queue_batch_publish(
        batch_id=batch_id,
        job_ids_filter=payload.job_ids if payload is not None else None,
    )
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="ingestion.batch_published",
        resource_type="ingestion_job",
        resource_id=batch_id,
        organisation_unit_id=current_user.organisation_unit_id,
        details={"batch_id": str(batch_id), "queued_count": len(selected_job_ids)},
        commit=True,
    )
    if selected_job_ids:
        await arq_pool.enqueue_job(
            "index_ingestion_batch",
            tenant_schema=ctx.schema_name,
            published_by=str(current_user.user_id),
            items=index_items,
        )
    return PublishBatchResponse(
        batch_id=batch_id,
        queued_count=len(selected_job_ids),
        job_ids=selected_job_ids,
    )


@admin_ingestion_router.delete(
    "",
    response_model=DeleteAllIngestionResponse,
    summary="Delete All Knowledge Upload Data (Articles, Versions, Chunks, Jobs)",
)
async def delete_all_ingestion_data(
    request: Request,
    current_user: Annotated[
        CurrentUserContext, Depends(require_permission(Permission.ARTICLE_DELETE))
    ],
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
    repo: Annotated[IngestionRepository, Depends(get_ingestion_repository)],
    delete_categories: Annotated[bool, Query()] = False,
) -> DeleteAllIngestionResponse:
    try:
        result = await repo.delete_all_ingestion_data(
            role_name=current_user.role_name,
            user_org_unit_id=current_user.organisation_unit_id,
            delete_categories=delete_categories,
            staging_dir=settings.INGESTION_STAGING_DIR,
        )
    except KnowledgeBaseError as exc:
        _raise_http_error(exc)
    await record_audit_event(
        ctx.session,
        request=request,
        actor=current_user,
        action="ingestion.deleted_all",
        resource_type="ingestion_job",
        organisation_unit_id=current_user.organisation_unit_id,
        details=result.model_dump(mode="json"),
        commit=True,
    )
    return result
