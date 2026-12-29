from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    and_,
    column,
    exists,
    func,
    or_,
    select,
    table,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_base.application.dtos import (
    ArticleFeedbackListResponse,
    ArticleFeedbackResponse,
)
from app.modules.knowledge_base.application.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.knowledge_base.infrastructure.scope_repository import (
    assert_org_unit_in_scope,
    get_accessible_org_unit_ids,
)

_fb_tbl = table(
    "article_feedback",
    column("id"),
    column("article_id"),
    column("article_version_id"),
    column("submitted_by"),
    column("is_helpful"),
    column("reason_tag"),
    column("comment"),
    column("status"),
    column("resolved_by"),
    column("resolved_in_version_id"),
    column("created_at"),
    column("resolved_at"),
).alias("f")
_art_tbl = table(
    "articles",
    column("id"),
    column("title"),
    column("slug"),
    column("organisation_unit_id"),
    column("author_id"),
).alias("a")
_av_tbl = table(
    "article_versions",
    column("id"),
    column("article_id"),
    column("version_number"),
    column("created_by"),
).alias("av")
_rv_tbl = table("article_versions", column("id"), column("version_number")).alias("rv")
_ou_tbl = table("organisation_units", column("id"), column("name")).alias("ou")
_su_tbl = table("users", column("id"), column("name")).alias("su")
_ru_tbl = table("users", column("id"), column("name")).alias("ru")


def _as_uuid(value: Any) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


class SqlAlchemyFeedbackRepository:
    """Tenant-scoped SQLAlchemy implementation for article feedback."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _get_hydrated_feedback(
        self, feedback_id: UUID
    ) -> ArticleFeedbackResponse:
        row = (
            await self._db.execute(
                text(
                    """
                    SELECT
                        f.id,
                        f.article_id,
                        a.title AS article_title,
                        a.slug AS article_slug,
                        f.article_version_id,
                        av.version_number,
                        a.organisation_unit_id,
                        ou.name AS organisation_unit_name,
                        f.submitted_by,
                        su.name AS submitted_by_name,
                        f.is_helpful,
                        f.reason_tag,
                        f.comment,
                        f.status,
                        f.resolved_by,
                        ru.name AS resolved_by_name,
                        f.resolved_in_version_id,
                        rv.version_number AS resolved_in_version_number,
                        f.created_at,
                        f.resolved_at
                    FROM article_feedback f
                    INNER JOIN articles a ON a.id = f.article_id
                    LEFT JOIN article_versions av ON av.id = f.article_version_id
                    LEFT JOIN article_versions rv ON rv.id = f.resolved_in_version_id
                    LEFT JOIN organisation_units ou ON ou.id = a.organisation_unit_id
                    LEFT JOIN users su ON su.id = f.submitted_by
                    LEFT JOIN users ru ON ru.id = f.resolved_by
                    WHERE f.id = :feedback_id
                    """
                ),
                {"feedback_id": feedback_id},
            )
        ).first()
        if row is None:
            raise NotFoundError("Feedback not found.")
        return self._row_to_dto(row)

    @staticmethod
    def _row_to_dto(row: Any) -> ArticleFeedbackResponse:
        return ArticleFeedbackResponse(
            id=_as_uuid(row.id),
            article_id=_as_uuid(row.article_id),
            article_title=str(row.article_title)
            if row.article_title is not None
            else None,
            article_slug=str(row.article_slug)
            if row.article_slug is not None
            else None,
            article_version_id=_as_uuid(row.article_version_id),
            version_number=int(row.version_number)
            if row.version_number is not None
            else None,
            organisation_unit_id=_as_uuid(row.organisation_unit_id)
            if row.organisation_unit_id is not None
            else None,
            organisation_unit_name=str(row.organisation_unit_name)
            if row.organisation_unit_name is not None
            else None,
            submitted_by=_as_uuid(row.submitted_by),
            submitted_by_name=str(row.submitted_by_name)
            if row.submitted_by_name is not None
            else None,
            is_helpful=bool(row.is_helpful),
            reason_tag=str(row.reason_tag) if row.reason_tag is not None else None,
            comment=str(row.comment) if row.comment is not None else None,
            status=str(row.status),
            resolved_by=_as_uuid(row.resolved_by)
            if row.resolved_by is not None
            else None,
            resolved_by_name=str(row.resolved_by_name)
            if row.resolved_by_name is not None
            else None,
            resolved_in_version_id=_as_uuid(row.resolved_in_version_id)
            if row.resolved_in_version_id is not None
            else None,
            resolved_in_version_number=int(row.resolved_in_version_number)
            if row.resolved_in_version_number is not None
            else None,
            created_at=row.created_at,
            resolved_at=row.resolved_at,
        )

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
    ) -> ArticleFeedbackResponse:
        article = (
            await self._db.execute(
                text(
                    """
                    SELECT organisation_unit_id, status, published_version_id
                    FROM articles
                    WHERE id = :article_id
                    """
                ),
                {"article_id": article_id},
            )
        ).first()
        if article is None:
            raise NotFoundError("Article not found.")

        await assert_org_unit_in_scope(
            self._db,
            role_name,
            user_org_unit_id,
            _as_uuid(article.organisation_unit_id),
        )

        if str(article.status) != "published" or article.published_version_id is None:
            raise ConflictError(
                "Feedback can only be submitted for published articles."
            )

        existing_open = (
            await self._db.execute(
                text(
                    """
                    SELECT id
                    FROM article_feedback
                    WHERE article_id = :article_id
                      AND submitted_by = :submitted_by
                      AND status = 'open'
                    LIMIT 1
                    """
                ),
                {"article_id": article_id, "submitted_by": user_id},
            )
        ).first()
        if existing_open is not None:
            raise ConflictError(
                "You already have open feedback for this article. "
                "Please wait until it is resolved before submitting another."
            )

        try:
            inserted_id = (
                await self._db.execute(
                    text(
                        """
                        INSERT INTO article_feedback (
                            article_id,
                            article_version_id,
                            submitted_by,
                            is_helpful,
                            reason_tag,
                            comment,
                            status
                        )
                        VALUES (
                            :article_id,
                            :article_version_id,
                            :submitted_by,
                            :is_helpful,
                            :reason_tag,
                            :comment,
                            'open'
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "article_id": article_id,
                        "article_version_id": _as_uuid(article.published_version_id),
                        "submitted_by": user_id,
                        "is_helpful": is_helpful,
                        "reason_tag": reason_tag,
                        "comment": comment,
                    },
                )
            ).scalar_one()
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise ConflictError(
                "You already have open feedback for this article. "
                "Please wait until it is resolved before submitting another."
            ) from exc

        return await self._get_hydrated_feedback(_as_uuid(inserted_id))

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
    ) -> ArticleFeedbackListResponse:
        article = (
            await self._db.execute(
                text(
                    "SELECT organisation_unit_id FROM articles WHERE id = :article_id"
                ),
                {"article_id": article_id},
            )
        ).first()
        if article is None:
            raise NotFoundError("Article not found.")

        await assert_org_unit_in_scope(
            self._db,
            role_name,
            user_org_unit_id,
            _as_uuid(article.organisation_unit_id),
        )

        conditions: list[ColumnElement[bool]] = [_fb_tbl.c.article_id == article_id]

        if feedback_status is not None:
            conditions.append(_fb_tbl.c.status == feedback_status)
        if is_helpful is not None:
            conditions.append(_fb_tbl.c.is_helpful == is_helpful)
        if reason_tag is not None:
            conditions.append(_fb_tbl.c.reason_tag == reason_tag)
        if version_id is not None:
            conditions.append(_fb_tbl.c.article_version_id == version_id)

        return await self._query_feedback_page(
            conditions=conditions,
            page=page,
            page_size=page_size,
            summary_article_id=article_id,
        )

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
    ) -> ArticleFeedbackListResponse:
        allowed_ids = await get_accessible_org_unit_ids(
            self._db, role_name, user_org_unit_id
        )

        conditions: list[ColumnElement[bool]] = []

        if organisation_unit_id is not None:
            ou_exists = (
                await self._db.execute(
                    text("SELECT 1 FROM organisation_units WHERE id = :ou_id"),
                    {"ou_id": organisation_unit_id},
                )
            ).first()
            if ou_exists is None:
                raise NotFoundError("Organisation unit not found.")
            if allowed_ids is not None and organisation_unit_id not in allowed_ids:
                raise ForbiddenError(
                    "You do not have access to this organisation unit."
                )
            conditions.append(_art_tbl.c.organisation_unit_id == organisation_unit_id)
        elif allowed_ids is not None:
            if not allowed_ids:
                return ArticleFeedbackListResponse(
                    items=[], total=0, page=page, page_size=page_size
                )
            conditions.append(_art_tbl.c.organisation_unit_id.in_(allowed_ids))

        if authored_by_me:
            av_auth = _av_tbl.alias("av_auth")
            conditions.append(
                or_(
                    _art_tbl.c.author_id == user_id,
                    exists(
                        select(1)
                        .select_from(av_auth)
                        .where(
                            and_(
                                av_auth.c.article_id == _art_tbl.c.id,
                                av_auth.c.created_by == user_id,
                            )
                        )
                    ),
                )
            )

        if feedback_status is not None:
            conditions.append(_fb_tbl.c.status == feedback_status)
        if reason_tag is not None:
            conditions.append(_fb_tbl.c.reason_tag == reason_tag)

        return await self._query_feedback_page(
            conditions=conditions,
            page=page,
            page_size=page_size,
            summary_article_id=None,
        )

    async def _query_feedback_page(
        self,
        *,
        conditions: list[ColumnElement[bool]],
        page: int,
        page_size: int,
        summary_article_id: UUID | None,
    ) -> ArticleFeedbackListResponse:
        fb_art_join = _fb_tbl.join(_art_tbl, _art_tbl.c.id == _fb_tbl.c.article_id)
        count_stmt = select(func.count()).select_from(fb_art_join)
        if conditions:
            count_stmt = count_stmt.where(and_(*conditions))
        total = int((await self._db.execute(count_stmt)).scalar_one())

        if summary_article_id is not None:
            counts_stmt = (
                select(
                    func.count()
                    .filter(_fb_tbl.c.is_helpful.is_(True))
                    .label("helpful_count"),
                    func.count()
                    .filter(_fb_tbl.c.is_helpful.is_(False))
                    .label("unhelpful_count"),
                    func.count().filter(_fb_tbl.c.status == "open").label("open_count"),
                )
                .select_from(_fb_tbl)
                .where(_fb_tbl.c.article_id == summary_article_id)
            )
        else:
            counts_stmt = select(
                func.count()
                .filter(_fb_tbl.c.is_helpful.is_(True))
                .label("helpful_count"),
                func.count()
                .filter(_fb_tbl.c.is_helpful.is_(False))
                .label("unhelpful_count"),
                func.count().filter(_fb_tbl.c.status == "open").label("open_count"),
            ).select_from(fb_art_join)
            if conditions:
                counts_stmt = counts_stmt.where(and_(*conditions))
        counts_row = (await self._db.execute(counts_stmt)).first()

        offset = (page - 1) * page_size
        list_stmt = select(
            _fb_tbl.c.id,
            _fb_tbl.c.article_id,
            _art_tbl.c.title.label("article_title"),
            _art_tbl.c.slug.label("article_slug"),
            _fb_tbl.c.article_version_id,
            _av_tbl.c.version_number,
            _art_tbl.c.organisation_unit_id,
            _ou_tbl.c.name.label("organisation_unit_name"),
            _fb_tbl.c.submitted_by,
            _su_tbl.c.name.label("submitted_by_name"),
            _fb_tbl.c.is_helpful,
            _fb_tbl.c.reason_tag,
            _fb_tbl.c.comment,
            _fb_tbl.c.status,
            _fb_tbl.c.resolved_by,
            _ru_tbl.c.name.label("resolved_by_name"),
            _fb_tbl.c.resolved_in_version_id,
            _rv_tbl.c.version_number.label("resolved_in_version_number"),
            _fb_tbl.c.created_at,
            _fb_tbl.c.resolved_at,
        ).select_from(
            fb_art_join.outerjoin(_av_tbl, _av_tbl.c.id == _fb_tbl.c.article_version_id)
            .outerjoin(_rv_tbl, _rv_tbl.c.id == _fb_tbl.c.resolved_in_version_id)
            .outerjoin(_ou_tbl, _ou_tbl.c.id == _art_tbl.c.organisation_unit_id)
            .outerjoin(_su_tbl, _su_tbl.c.id == _fb_tbl.c.submitted_by)
            .outerjoin(_ru_tbl, _ru_tbl.c.id == _fb_tbl.c.resolved_by)
        )
        if conditions:
            list_stmt = list_stmt.where(and_(*conditions))
        list_stmt = (
            list_stmt.order_by(_fb_tbl.c.created_at.desc())
            .limit(page_size)
            .offset(offset)
        )
        rows = (await self._db.execute(list_stmt)).all()

        return ArticleFeedbackListResponse(
            items=[self._row_to_dto(r) for r in rows],
            total=total,
            page=page,
            page_size=page_size,
            helpful_count=int(counts_row.helpful_count or 0) if counts_row else 0,
            unhelpful_count=int(counts_row.unhelpful_count or 0) if counts_row else 0,
            open_count=int(counts_row.open_count or 0) if counts_row else 0,
        )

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
    ) -> ArticleFeedbackResponse:
        article = (
            await self._db.execute(
                text(
                    "SELECT organisation_unit_id FROM articles WHERE id = :article_id"
                ),
                {"article_id": article_id},
            )
        ).first()
        if article is None:
            raise NotFoundError("Article not found.")

        await assert_org_unit_in_scope(
            self._db,
            role_name,
            user_org_unit_id,
            _as_uuid(article.organisation_unit_id),
        )

        feedback = (
            await self._db.execute(
                text(
                    """
                    SELECT id FROM article_feedback
                    WHERE id = :feedback_id AND article_id = :article_id
                    """
                ),
                {"feedback_id": feedback_id, "article_id": article_id},
            )
        ).first()
        if feedback is None:
            raise NotFoundError("Feedback not found for this article.")

        if resolved_in_version_id is not None:
            ver = (
                await self._db.execute(
                    text(
                        """
                        SELECT id FROM article_versions
                        WHERE id = :version_id AND article_id = :article_id
                        """
                    ),
                    {"version_id": resolved_in_version_id, "article_id": article_id},
                )
            ).first()
            if ver is None:
                raise BadRequestError(
                    "resolved_in_version_id does not belong to this article."
                )

        await self._db.execute(
            text(
                """
                UPDATE article_feedback
                SET status = :status,
                    resolved_by = :resolved_by,
                    resolved_in_version_id = :resolved_in_version_id,
                    resolved_at = now()
                WHERE id = :feedback_id
                """
            ),
            {
                "status": status,
                "resolved_by": user_id,
                "resolved_in_version_id": resolved_in_version_id,
                "feedback_id": feedback_id,
            },
        )
        await self._db.commit()
        return await self._get_hydrated_feedback(feedback_id)
