from typing import Annotated

from fastapi import Depends

from app.composition.identity import TenantContext, get_tenant_context
from app.modules.knowledge_base.infrastructure.article_repository import (
    SqlAlchemyArticleRepository,
)
from app.modules.knowledge_base.infrastructure.category_repository import (
    SqlAlchemyCategoryRepository,
)
from app.modules.knowledge_base.infrastructure.feedback_repository import (
    SqlAlchemyFeedbackRepository,
)
from app.modules.knowledge_base.infrastructure.ingestion_repository import (
    SqlAlchemyIngestionRepository,
)
from app.modules.knowledge_base.infrastructure.ingestion_service import (
    process_single_ingestion_job,
)
from app.modules.knowledge_base.infrastructure.rag_indexer import (
    index_article_version,
)


def get_category_repository(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> SqlAlchemyCategoryRepository:
    return SqlAlchemyCategoryRepository(ctx.session)


def get_article_repository(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> SqlAlchemyArticleRepository:
    return SqlAlchemyArticleRepository(ctx.session)


def get_ingestion_repository(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> SqlAlchemyIngestionRepository:
    return SqlAlchemyIngestionRepository(ctx.session)


def get_feedback_repository(
    ctx: Annotated[TenantContext, Depends(get_tenant_context)],
) -> SqlAlchemyFeedbackRepository:
    return SqlAlchemyFeedbackRepository(ctx.session)


__all__ = [
    "get_article_repository",
    "get_category_repository",
    "get_feedback_repository",
    "get_ingestion_repository",
    "index_article_version",
    "process_single_ingestion_job",
]
