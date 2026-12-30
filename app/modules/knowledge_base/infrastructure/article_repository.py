from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    String,
    and_,
    cast,
    column,
    exists,
    func,
    literal,
    or_,
    select,
    table,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_base.application.dtos import (
    ArticleListItem,
    ArticleListResponse,
    ArticleResponse,
    ArticleVersionResponse,
    ReviewQueueItem,
    ReviewQueueResponse,
)
from app.modules.knowledge_base.application.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.knowledge_base.infrastructure.ingestion_service import (
    compute_content_hash,
    slugify,
)
from app.modules.knowledge_base.infrastructure.scope_repository import (
    assert_org_unit_in_scope,
    get_accessible_org_unit_ids,
)

_art_tbl = table(
    "articles",
    column("id"),
    column("title"),
    column("slug"),
    column("summary"),
    column("status"),
    column("category_id"),
    column("organisation_unit_id"),
    column("author_id"),
    column("published_version_id"),
    column("published_at"),
    column("created_at"),
    column("updated_at"),
).alias("a")
_av_tbl = table(
    "article_versions",
    column("id"),
    column("article_id"),
    column("version_number"),
    column("title"),
    column("summary"),
    column("change_note"),
    column("status"),
    column("created_by"),
    column("updated_at"),
)
_cat_tbl = table("categories", column("id"), column("name")).alias("c")
_ou_tbl = table(
    "organisation_units", column("id"), column("name"), column("path")
).alias("ou")
_usr_tbl = table("users", column("id"), column("name")).alias("u")


def _as_uuid(val: Any) -> UUID:
    return val if isinstance(val, UUID) else UUID(str(val))


def _row_to_version(row: Any) -> ArticleVersionResponse:
    return ArticleVersionResponse(
        id=_as_uuid(row.id),
        article_id=_as_uuid(row.article_id),
        version_number=int(row.version_number),
        title=str(row.title),
        summary=row.summary,
        content=str(row.content),
        content_hash=str(row.content_hash),
        status=str(row.status),
        change_note=row.change_note,
        created_by=_as_uuid(row.created_by),
        created_by_name=getattr(row, "created_by_name", None),
        reviewed_by=_as_uuid(row.reviewed_by) if row.reviewed_by else None,
        reviewed_by_name=getattr(row, "reviewed_by_name", None),
        reviewed_at=getattr(row, "reviewed_at", None),
        review_note=getattr(row, "review_note", None),
        published_by=_as_uuid(row.published_by) if row.published_by else None,
        published_by_name=getattr(row, "published_by_name", None),
        published_at=row.published_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAlchemyArticleRepository:
    """SQLAlchemy adapter for articles, versions, review queue, and publishing."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _validate_category_in_org(
        self, category_id: UUID, org_unit_id: UUID
    ) -> None:
        row = (
            await self._session.execute(
                text("SELECT id, organisation_unit_id FROM categories WHERE id = :id"),
                {"id": category_id},
            )
        ).first()
        if row is None:
            raise NotFoundError(f"Category '{category_id}' was not found.")
        if _as_uuid(row.organisation_unit_id) != org_unit_id:
            raise BadRequestError(
                "Category does not belong to the target organisation unit."
            )

    async def _generate_unique_article_slug(self, title: str) -> str:
        base = slugify(title, max_length=240, default="article")
        exists = (
            await self._session.execute(
                text("SELECT 1 FROM articles WHERE slug = :slug"),
                {"slug": base},
            )
        ).first()
        if exists is None:
            return base
        return f"{base[:248]}-{uuid4().hex[:8]}"

    async def _fetch_version_by_id(
        self, article_id: UUID, version_id: UUID
    ) -> ArticleVersionResponse | None:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        av.*,
                        uc.name AS created_by_name,
                        ur.name AS reviewed_by_name,
                        up.name AS published_by_name
                    FROM article_versions av
                    LEFT JOIN users uc ON uc.id = av.created_by
                    LEFT JOIN users ur ON ur.id = av.reviewed_by
                    LEFT JOIN users up ON up.id = av.published_by
                    WHERE av.id = :version_id AND av.article_id = :article_id
                    """
                ),
                {"version_id": version_id, "article_id": article_id},
            )
        ).first()
        return _row_to_version(row) if row is not None else None

    async def _get_article_meta(
        self, article_id: UUID
    ) -> tuple[UUID, UUID, UUID | None, str]:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT organisation_unit_id, author_id, published_version_id, status
                    FROM articles
                    WHERE id = :id
                    """
                ),
                {"id": article_id},
            )
        ).first()
        if row is None:
            raise NotFoundError(f"Article '{article_id}' was not found.")
        return (
            _as_uuid(row.organisation_unit_id),
            _as_uuid(row.author_id),
            _as_uuid(row.published_version_id) if row.published_version_id else None,
            str(row.status),
        )

    async def _fetch_hydrated_article(
        self,
        article_id: UUID,
        *,
        version_id: UUID | None = None,
        visibility_role: str = "author",
    ) -> ArticleResponse:
        row = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        a.id, a.title, a.slug, a.summary, a.content, a.status,
                        a.category_id, c.name AS category_name,
                        a.organisation_unit_id,
                        ou.name AS organisation_unit_name,
                        ou.path::text AS organisation_unit_path,
                        a.author_id, u.name AS author_name,
                        a.published_version_id,
                        pv.version_number AS published_version_number,
                        lv.id AS latest_version_id,
                        lv.version_number AS latest_version_number,
                        lv.status AS latest_version_status,
                        a.published_at, a.created_at, a.updated_at
                    FROM articles a
                    LEFT JOIN categories c ON c.id = a.category_id
                    LEFT JOIN organisation_units ou ON ou.id = a.organisation_unit_id
                    LEFT JOIN users u ON u.id = a.author_id
                    LEFT JOIN article_versions pv ON pv.id = a.published_version_id
                    LEFT JOIN LATERAL (
                        SELECT id, version_number, status
                        FROM article_versions
                        WHERE article_id = a.id
                        ORDER BY version_number DESC
                        LIMIT 1
                    ) lv ON TRUE
                    WHERE a.id = :article_id
                    """
                ),
                {"article_id": article_id},
            )
        ).first()
        if row is None:
            raise NotFoundError(f"Article '{article_id}' was not found.")

        if visibility_role == "viewer":
            if row.published_version_id is None or str(row.status) != "published":
                raise NotFoundError(f"Article '{article_id}' was not found.")
            pub_vid = _as_uuid(row.published_version_id)
            if version_id is not None and version_id != pub_vid:
                raise ForbiddenError(
                    "Viewers may only access published article versions."
                )
            target_vid: UUID | None = pub_vid
        elif visibility_role == "publisher":
            latest_vid = (
                _as_uuid(row.latest_version_id) if row.latest_version_id else None
            )
            pub_vid_opt = (
                _as_uuid(row.published_version_id) if row.published_version_id else None
            )
            if version_id is not None:
                target_vid = version_id
            elif row.latest_version_status == "approved" and latest_vid is not None:
                target_vid = latest_vid
            elif pub_vid_opt is not None:
                target_vid = pub_vid_opt
            elif str(row.status) == "archived":
                target_vid = latest_vid
            else:
                raise ForbiddenError(
                    "Publishers may only view approved or published article versions."
                )
        else:
            target_vid = version_id or (
                _as_uuid(row.latest_version_id) if row.latest_version_id else None
            )

        active_version: ArticleVersionResponse | None = None
        if target_vid is not None:
            active_version = await self._fetch_version_by_id(article_id, target_vid)
            if active_version is None:
                raise NotFoundError(
                    f"Version '{target_vid}' for article '{article_id}' was not found."
                )
            if (
                visibility_role == "publisher"
                and version_id is not None
                and active_version.status not in ("approved", "published", "superseded")
            ):
                raise ForbiddenError(
                    "Publishers may only view approved or published article versions."
                )

        display_title = active_version.title if active_version else str(row.title)
        display_summary = active_version.summary if active_version else row.summary
        display_content = active_version.content if active_version else str(row.content)

        return ArticleResponse(
            id=_as_uuid(row.id),
            title=display_title,
            slug=str(row.slug),
            summary=display_summary,
            content=display_content,
            status=str(row.status),
            category_id=_as_uuid(row.category_id),
            category_name=row.category_name,
            organisation_unit_id=_as_uuid(row.organisation_unit_id),
            organisation_unit_name=row.organisation_unit_name,
            organisation_unit_path=row.organisation_unit_path,
            author_id=_as_uuid(row.author_id),
            author_name=row.author_name,
            published_version_id=(
                _as_uuid(row.published_version_id) if row.published_version_id else None
            ),
            published_version_number=(
                int(row.published_version_number)
                if row.published_version_number is not None
                else None
            ),
            latest_version_id=(
                _as_uuid(row.latest_version_id) if row.latest_version_id else None
            ),
            latest_version_number=(
                int(row.latest_version_number)
                if row.latest_version_number is not None
                else None
            ),
            latest_version_status=row.latest_version_status,
            active_version=active_version,
            published_at=row.published_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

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
    ) -> ArticleListResponse:
        allowed_ids = await get_accessible_org_unit_ids(
            self._session, role_name, user_org_unit_id
        )
        if (
            organisation_unit_id is not None
            and allowed_ids is not None
            and organisation_unit_id not in allowed_ids
        ):
            raise ForbiddenError("You do not have access to this organisation unit.")

        if allowed_ids is not None and len(allowed_ids) == 0:
            return ArticleListResponse(
                items=[], total=0, page=page, page_size=page_size
            )

        viewer_only = visibility_role == "viewer"
        pv = _av_tbl.alias("pv")
        lv_sub = _av_tbl.alias("lv_sub")
        lv = (
            select(lv_sub.c.version_number, lv_sub.c.status)
            .where(lv_sub.c.article_id == _art_tbl.c.id)
            .order_by(lv_sub.c.version_number.desc())
            .limit(1)
            .lateral("lv")
        )

        conditions: list[Any] = []
        if allowed_ids is not None:
            conditions.append(_art_tbl.c.organisation_unit_id.in_(allowed_ids))
        if organisation_unit_id is not None:
            conditions.append(_art_tbl.c.organisation_unit_id == organisation_unit_id)
        if category_id is not None:
            conditions.append(_art_tbl.c.category_id == category_id)
        if created_by_me:
            av_me = _av_tbl.alias("av_me")
            conditions.append(
                or_(
                    _art_tbl.c.author_id == user_id,
                    exists(
                        select(1)
                        .select_from(av_me)
                        .where(
                            and_(
                                av_me.c.article_id == _art_tbl.c.id,
                                av_me.c.created_by == user_id,
                            )
                        )
                    ),
                )
            )

        if visibility_role == "viewer":
            conditions.append(_art_tbl.c.status == "published")
            conditions.append(_art_tbl.c.published_version_id.is_not(None))
        elif visibility_role == "publisher":
            conditions.append(
                or_(
                    _art_tbl.c.status.in_(["published", "archived"]),
                    lv.c.status == "approved",
                )
            )
        elif visibility_role == "reviewer":
            conditions.append(
                or_(
                    _art_tbl.c.status == "published",
                    lv.c.status.in_(["in_review", "approved", "rejected", "published"]),
                )
            )

        if not viewer_only:
            if version_status is not None and version_status.strip():
                conditions.append(lv.c.status == version_status.strip())
            if article_status is not None and article_status.strip():
                clean_status = article_status.strip()
                if clean_status == "approved":
                    conditions.append(
                        or_(
                            _art_tbl.c.status == "approved",
                            lv.c.status == "approved",
                        )
                    )
                else:
                    conditions.append(_art_tbl.c.status == clean_status)

        if search is not None and search.strip():
            pattern = f"%{search.strip()}%"
            if viewer_only:
                conditions.append(
                    or_(pv.c.title.ilike(pattern), pv.c.summary.ilike(pattern))
                )
            else:
                conditions.append(
                    or_(
                        _art_tbl.c.title.ilike(pattern),
                        _art_tbl.c.summary.ilike(pattern),
                    )
                )

        count_from = _art_tbl.outerjoin(
            pv, pv.c.id == _art_tbl.c.published_version_id
        ).outerjoin(lv, literal(True))
        count_stmt = select(func.count()).select_from(count_from)
        if conditions:
            count_stmt = count_stmt.where(and_(*conditions))
        total = int((await self._session.execute(count_stmt)).scalar_one() or 0)

        title_expr = (
            func.coalesce(pv.c.title, _art_tbl.c.title)
            if viewer_only
            else _art_tbl.c.title
        )
        summary_expr = (
            func.coalesce(pv.c.summary, _art_tbl.c.summary)
            if viewer_only
            else _art_tbl.c.summary
        )

        list_from = (
            _art_tbl.outerjoin(_cat_tbl, _cat_tbl.c.id == _art_tbl.c.category_id)
            .outerjoin(_ou_tbl, _ou_tbl.c.id == _art_tbl.c.organisation_unit_id)
            .outerjoin(_usr_tbl, _usr_tbl.c.id == _art_tbl.c.author_id)
            .outerjoin(pv, pv.c.id == _art_tbl.c.published_version_id)
            .outerjoin(lv, literal(True))
        )
        list_stmt = select(
            _art_tbl.c.id,
            title_expr.label("title"),
            _art_tbl.c.slug,
            summary_expr.label("summary"),
            _art_tbl.c.status,
            _art_tbl.c.category_id,
            _cat_tbl.c.name.label("category_name"),
            _art_tbl.c.organisation_unit_id,
            _ou_tbl.c.name.label("organisation_unit_name"),
            cast(_ou_tbl.c.path, String).label("organisation_unit_path"),
            _art_tbl.c.author_id,
            _usr_tbl.c.name.label("author_name"),
            _art_tbl.c.published_version_id,
            pv.c.version_number.label("published_version_number"),
            lv.c.version_number.label("latest_version_number"),
            lv.c.status.label("latest_version_status"),
            _art_tbl.c.published_at,
            _art_tbl.c.created_at,
            _art_tbl.c.updated_at,
        ).select_from(list_from)
        if conditions:
            list_stmt = list_stmt.where(and_(*conditions))
        list_stmt = (
            list_stmt.order_by(_art_tbl.c.updated_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        rows = (await self._session.execute(list_stmt)).all()

        items = [
            ArticleListItem(
                id=_as_uuid(r.id),
                title=str(r.title),
                slug=str(r.slug),
                summary=r.summary,
                status=str(r.status),
                category_id=_as_uuid(r.category_id),
                category_name=r.category_name,
                organisation_unit_id=_as_uuid(r.organisation_unit_id),
                organisation_unit_name=r.organisation_unit_name,
                organisation_unit_path=r.organisation_unit_path,
                author_id=_as_uuid(r.author_id),
                author_name=r.author_name,
                published_version_id=(
                    _as_uuid(r.published_version_id) if r.published_version_id else None
                ),
                published_version_number=(
                    int(r.published_version_number)
                    if r.published_version_number is not None
                    else None
                ),
                latest_version_number=(
                    int(r.latest_version_number)
                    if r.latest_version_number is not None
                    else None
                ),
                latest_version_status=r.latest_version_status,
                published_at=r.published_at,
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ]
        return ArticleListResponse(
            items=items, total=total, page=page, page_size=page_size
        )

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
    ) -> ReviewQueueResponse:
        if organisation_unit_id is not None:
            org_exists = (
                await self._session.execute(
                    text("SELECT 1 FROM organisation_units WHERE id = :id"),
                    {"id": organisation_unit_id},
                )
            ).first()
            if org_exists is None:
                raise NotFoundError(
                    f"Organisation unit '{organisation_unit_id}' was not found."
                )
            await assert_org_unit_in_scope(
                self._session, role_name, user_org_unit_id, organisation_unit_id
            )
            allowed_ids: set[UUID] | None = {organisation_unit_id}
        else:
            if role_name != "admin" and user_org_unit_id is None:
                raise ForbiddenError(
                    "You must be assigned to an organisation unit to access the review queue."
                )
            allowed_ids = await get_accessible_org_unit_ids(
                self._session, role_name, user_org_unit_id
            )
            if allowed_ids is not None and len(allowed_ids) == 0:
                raise ForbiddenError("You do not have access to any organisation unit.")

        pv = _av_tbl.alias("pv")
        us = _usr_tbl.alias("us")
        lv_sub = _av_tbl.alias("lv_sub")
        lv = (
            select(
                lv_sub.c.id,
                lv_sub.c.version_number,
                lv_sub.c.title,
                lv_sub.c.summary,
                lv_sub.c.change_note,
                lv_sub.c.status,
                lv_sub.c.created_by,
                lv_sub.c.updated_at,
            )
            .where(lv_sub.c.article_id == _art_tbl.c.id)
            .order_by(lv_sub.c.version_number.desc())
            .limit(1)
            .lateral("lv")
        )

        conditions: list[Any] = [lv.c.status == "in_review"]
        if allowed_ids is not None:
            conditions.append(_art_tbl.c.organisation_unit_id.in_(allowed_ids))
        if category_id is not None:
            conditions.append(_art_tbl.c.category_id == category_id)
        if search is not None and search.strip():
            pattern = f"%{search.strip()}%"
            conditions.append(
                or_(lv.c.title.ilike(pattern), lv.c.summary.ilike(pattern))
            )

        rq_count_from = _art_tbl.join(lv, literal(True))
        total = int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(rq_count_from)
                    .where(and_(*conditions))
                )
            ).scalar_one()
            or 0
        )

        rq_list_from = (
            rq_count_from.outerjoin(pv, pv.c.id == _art_tbl.c.published_version_id)
            .join(_ou_tbl, _ou_tbl.c.id == _art_tbl.c.organisation_unit_id)
            .outerjoin(_cat_tbl, _cat_tbl.c.id == _art_tbl.c.category_id)
            .outerjoin(us, us.c.id == lv.c.created_by)
        )
        rq_stmt = (
            select(
                _art_tbl.c.id.label("article_id"),
                _art_tbl.c.slug,
                _art_tbl.c.published_version_id,
                pv.c.version_number.label("published_version_number"),
                lv.c.id.label("version_id"),
                lv.c.version_number,
                lv.c.title,
                lv.c.summary,
                lv.c.change_note,
                lv.c.created_by.label("submitted_by_id"),
                us.c.name.label("submitted_by_name"),
                lv.c.updated_at.label("submitted_at"),
                _art_tbl.c.organisation_unit_id,
                _ou_tbl.c.name.label("organisation_unit_name"),
                cast(_ou_tbl.c.path, String).label("organisation_unit_path"),
                _art_tbl.c.category_id,
                _cat_tbl.c.name.label("category_name"),
            )
            .select_from(rq_list_from)
            .where(and_(*conditions))
            .order_by(lv.c.updated_at.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        rows = (await self._session.execute(rq_stmt)).all()

        items = [
            ReviewQueueItem(
                article_id=_as_uuid(r.article_id),
                slug=str(r.slug),
                version_id=_as_uuid(r.version_id),
                version_number=int(r.version_number),
                title=str(r.title),
                summary=r.summary,
                change_note=r.change_note,
                is_update=r.published_version_id is not None,
                published_version_number=(
                    int(r.published_version_number)
                    if r.published_version_number is not None
                    else None
                ),
                organisation_unit_id=_as_uuid(r.organisation_unit_id),
                organisation_unit_name=str(r.organisation_unit_name),
                organisation_unit_path=r.organisation_unit_path,
                category_id=_as_uuid(r.category_id) if r.category_id else None,
                category_name=r.category_name,
                submitted_by_id=_as_uuid(r.submitted_by_id),
                submitted_by_name=r.submitted_by_name,
                submitted_at=r.submitted_at,
            )
            for r in rows
        ]
        return ReviewQueueResponse(
            items=items, total=total, page=page, page_size=page_size
        )

    async def get_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
        visibility_role: str,
        version_id: UUID | None = None,
    ) -> ArticleResponse:
        org_id, _, _, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        return await self._fetch_hydrated_article(
            article_id, version_id=version_id, visibility_role=visibility_role
        )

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
    ) -> ArticleResponse:
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, organisation_unit_id
        )
        await self._validate_category_in_org(category_id, organisation_unit_id)

        article_id = uuid4()
        version_id = uuid4()
        slug = await self._generate_unique_article_slug(title)
        content_hash = compute_content_hash(title, content)

        await self._session.execute(
            text(
                """
                INSERT INTO articles (
                    id, title, slug, summary, content, category_id,
                    organisation_unit_id, author_id, status, published_version_id
                )
                VALUES (
                    :id, :title, :slug, :summary, :content, :category_id,
                    :org_unit_id, :author_id, 'draft', NULL
                )
                """
            ),
            {
                "id": article_id,
                "title": title,
                "slug": slug,
                "summary": summary,
                "content": content,
                "category_id": category_id,
                "org_unit_id": organisation_unit_id,
                "author_id": user_id,
            },
        )
        await self._session.execute(
            text(
                """
                INSERT INTO article_versions (
                    id, article_id, version_number, title, summary, content,
                    content_hash, status, change_note, created_by
                )
                VALUES (
                    :id, :article_id, 1, :title, :summary, :content,
                    :content_hash, 'draft', :change_note, :created_by
                )
                """
            ),
            {
                "id": version_id,
                "article_id": article_id,
                "title": title,
                "summary": summary,
                "content": content,
                "content_hash": content_hash,
                "change_note": change_note,
                "created_by": user_id,
            },
        )
        await self._session.commit()
        return await self._fetch_hydrated_article(
            article_id, version_id=version_id, visibility_role="author"
        )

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
    ) -> ArticleResponse:
        current_org_id, author_id, published_vid, _ = await self._get_article_meta(
            article_id
        )
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, current_org_id
        )
        if not can_edit_any and author_id != user_id:
            raise ForbiddenError("You may only edit your own draft articles.")

        article_row = (
            await self._session.execute(
                text(
                    "SELECT title, summary, content, category_id, organisation_unit_id "
                    "FROM articles WHERE id = :id"
                ),
                {"id": article_id},
            )
        ).one()

        target_org_id = (
            organisation_unit_id
            if "organisation_unit_id" in fields_set and organisation_unit_id is not None
            else current_org_id
        )
        target_cat_id = (
            category_id
            if "category_id" in fields_set and category_id is not None
            else _as_uuid(article_row.category_id)
        )

        if target_org_id != current_org_id:
            await assert_org_unit_in_scope(
                self._session, role_name, user_org_unit_id, target_org_id
            )
            org_exists = (
                await self._session.execute(
                    text("SELECT 1 FROM organisation_units WHERE id = :id"),
                    {"id": target_org_id},
                )
            ).first()
            if org_exists is None:
                raise NotFoundError(
                    f"Organisation unit '{target_org_id}' was not found."
                )

        if target_org_id != current_org_id or target_cat_id != _as_uuid(
            article_row.category_id
        ):
            await self._validate_category_in_org(target_cat_id, target_org_id)
            await self._session.execute(
                text(
                    """
                    UPDATE articles
                    SET organisation_unit_id = :org_unit_id,
                        category_id = :category_id,
                        updated_at = now()
                    WHERE id = :id
                    """
                ),
                {
                    "id": article_id,
                    "org_unit_id": target_org_id,
                    "category_id": target_cat_id,
                },
            )

        content_fields_touched = bool(
            {"title", "summary", "content", "change_note"} & fields_set
        )
        target_version_id: UUID | None = None
        if content_fields_touched:
            latest = (
                await self._session.execute(
                    text(
                        """
                        SELECT id, version_number, title, summary, content, status, change_note
                        FROM article_versions
                        WHERE article_id = :article_id
                        ORDER BY version_number DESC
                        LIMIT 1
                        """
                    ),
                    {"article_id": article_id},
                )
            ).first()

            if latest is not None and str(latest.status) in ("in_review", "approved"):
                raise ConflictError(
                    "Cannot edit a version that is currently in review or approved for publication."
                )

            base_title = str(latest.title) if latest else str(article_row.title)
            base_summary = latest.summary if latest else article_row.summary
            base_content = str(latest.content) if latest else str(article_row.content)

            new_title = (
                title if "title" in fields_set and title is not None else base_title
            )
            new_summary = summary if "summary" in fields_set else base_summary
            new_content = (
                content
                if "content" in fields_set and content is not None
                else base_content
            )
            new_note = (
                change_note
                if "change_note" in fields_set
                else (latest.change_note if latest else None)
            )
            new_hash = compute_content_hash(new_title, new_content)

            if latest is not None and str(latest.status) in ("draft", "rejected"):
                target_version_id = _as_uuid(latest.id)
                await self._session.execute(
                    text(
                        """
                        UPDATE article_versions
                        SET title = :title,
                            summary = :summary,
                            content = :content,
                            content_hash = :content_hash,
                            status = 'draft',
                            change_note = :change_note,
                            review_note = NULL,
                            updated_at = now()
                        WHERE id = :version_id
                        """
                    ),
                    {
                        "version_id": target_version_id,
                        "title": new_title,
                        "summary": new_summary,
                        "content": new_content,
                        "content_hash": new_hash,
                        "change_note": new_note,
                    },
                )
                if published_vid is None:
                    await self._session.execute(
                        text(
                            """
                            UPDATE articles
                            SET title = :title,
                                summary = :summary,
                                content = :content,
                                status = 'draft',
                                updated_at = now()
                            WHERE id = :id
                            """
                        ),
                        {
                            "id": article_id,
                            "title": new_title,
                            "summary": new_summary,
                            "content": new_content,
                        },
                    )
            else:
                next_num = int(latest.version_number) + 1 if latest else 1
                target_version_id = uuid4()
                await self._session.execute(
                    text(
                        """
                        INSERT INTO article_versions (
                            id, article_id, version_number, title, summary, content,
                            content_hash, status, change_note, created_by
                        )
                        VALUES (
                            :id, :article_id, :version_number, :title, :summary, :content,
                            :content_hash, 'draft', :change_note, :created_by
                        )
                        """
                    ),
                    {
                        "id": target_version_id,
                        "article_id": article_id,
                        "version_number": next_num,
                        "title": new_title,
                        "summary": new_summary,
                        "content": new_content,
                        "content_hash": new_hash,
                        "change_note": new_note,
                        "created_by": user_id,
                    },
                )

        await self._session.commit()
        return await self._fetch_hydrated_article(
            article_id, version_id=target_version_id
        )

    async def delete_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> None:
        org_id, _, _, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        await self._session.execute(
            text("DELETE FROM article_chunks WHERE article_id = :id"),
            {"id": article_id},
        )
        await self._session.execute(
            text("DELETE FROM articles WHERE id = :id"),
            {"id": article_id},
        )
        await self._session.commit()

    async def list_versions(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> list[ArticleVersionResponse]:
        org_id, _, _, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        rows = (
            await self._session.execute(
                text(
                    """
                    SELECT
                        av.*,
                        uc.name AS created_by_name,
                        ur.name AS reviewed_by_name,
                        up.name AS published_by_name
                    FROM article_versions av
                    LEFT JOIN users uc ON uc.id = av.created_by
                    LEFT JOIN users ur ON ur.id = av.reviewed_by
                    LEFT JOIN users up ON up.id = av.published_by
                    WHERE av.article_id = :article_id
                    ORDER BY av.version_number DESC
                    """
                ),
                {"article_id": article_id},
            )
        ).all()
        return [_row_to_version(r) for r in rows]

    async def submit_review(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> ArticleResponse:
        org_id, _, published_vid, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        latest = (
            await self._session.execute(
                text(
                    """
                    SELECT id, status
                    FROM article_versions
                    WHERE article_id = :article_id
                    ORDER BY version_number DESC
                    LIMIT 1
                    """
                ),
                {"article_id": article_id},
            )
        ).first()
        if latest is None or str(latest.status) not in ("draft", "rejected"):
            raise ConflictError(
                "No draft or rejected version is available to submit for review."
            )

        version_id = _as_uuid(latest.id)
        await self._session.execute(
            text(
                "UPDATE article_versions SET status = 'in_review', updated_at = now() WHERE id = :version_id"
            ),
            {"version_id": version_id},
        )
        if published_vid is None:
            await self._session.execute(
                text(
                    "UPDATE articles SET status = 'in_review', updated_at = now() WHERE id = :id"
                ),
                {"id": article_id},
            )
        await self._session.commit()
        return await self._fetch_hydrated_article(article_id, version_id=version_id)

    async def approve_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        review_note: str | None,
    ) -> ArticleResponse:
        org_id, _, published_vid, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        latest = (
            await self._session.execute(
                text(
                    """
                    SELECT id, status
                    FROM article_versions
                    WHERE article_id = :article_id
                    ORDER BY version_number DESC
                    LIMIT 1
                    """
                ),
                {"article_id": article_id},
            )
        ).first()
        if latest is None or str(latest.status) != "in_review":
            raise ConflictError("Only a version in 'in_review' status can be approved.")

        version_id = _as_uuid(latest.id)
        clean_note = review_note.strip() if review_note is not None else None
        await self._session.execute(
            text(
                """
                UPDATE article_versions
                SET status = 'approved',
                    reviewed_by = :reviewer_id,
                    reviewed_at = now(),
                    review_note = :review_note,
                    updated_at = now()
                WHERE id = :version_id
                """
            ),
            {
                "version_id": version_id,
                "reviewer_id": user_id,
                "review_note": clean_note,
            },
        )
        if published_vid is None:
            await self._session.execute(
                text(
                    "UPDATE articles SET status = 'approved', updated_at = now() WHERE id = :id"
                ),
                {"id": article_id},
            )
        await self._session.commit()
        return await self._fetch_hydrated_article(article_id, version_id=version_id)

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
    ) -> ArticleResponse:
        org_id, _, published_vid, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        latest = (
            await self._session.execute(
                text(
                    """
                    SELECT id, status
                    FROM article_versions
                    WHERE article_id = :article_id
                    ORDER BY version_number DESC
                    LIMIT 1
                    """
                ),
                {"article_id": article_id},
            )
        ).first()
        allowed_sources: set[str] = set()
        if can_review:
            allowed_sources.add("in_review")
        if can_publish:
            allowed_sources.add("approved")

        if latest is None or str(latest.status) not in allowed_sources:
            raise ConflictError(
                "No eligible version in 'in_review' or 'approved' status is available to reject."
            )

        version_id = _as_uuid(latest.id)
        await self._session.execute(
            text(
                """
                UPDATE article_versions
                SET status = 'rejected',
                    reviewed_by = :reviewer_id,
                    reviewed_at = now(),
                    review_note = :reason,
                    updated_at = now()
                WHERE id = :version_id
                """
            ),
            {"version_id": version_id, "reviewer_id": user_id, "reason": reason},
        )
        if published_vid is None:
            await self._session.execute(
                text(
                    "UPDATE articles SET status = 'rejected', updated_at = now() WHERE id = :id"
                ),
                {"id": article_id},
            )
        await self._session.commit()
        return await self._fetch_hydrated_article(article_id, version_id=version_id)

    async def publish_version(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        user_id: UUID,
        article_id: UUID,
        version_id: UUID | None,
    ) -> tuple[ArticleResponse, bool, str]:
        org_id, _, prev_published_vid, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )

        if version_id is not None:
            target = (
                await self._session.execute(
                    text(
                        """
                        SELECT id, title, summary, content, content_hash, status
                        FROM article_versions
                        WHERE id = :version_id AND article_id = :article_id
                        """
                    ),
                    {"version_id": version_id, "article_id": article_id},
                )
            ).first()
            if target is None:
                raise NotFoundError(f"Version '{version_id}' was not found.")
        else:
            target = (
                await self._session.execute(
                    text(
                        """
                        SELECT id, title, summary, content, content_hash, status
                        FROM article_versions
                        WHERE article_id = :article_id
                        ORDER BY version_number DESC
                        LIMIT 1
                        """
                    ),
                    {"article_id": article_id},
                )
            ).first()
            if target is None:
                raise ConflictError("Only reviewer-approved versions can be published.")

        if str(target.status) != "approved":
            raise ConflictError("Only reviewer-approved versions can be published.")

        target_vid = _as_uuid(target.id)
        prev_hash: str | None = None
        if prev_published_vid is not None:
            prev_hash_row = (
                await self._session.execute(
                    text("SELECT content_hash FROM article_versions WHERE id = :id"),
                    {"id": prev_published_vid},
                )
            ).first()
            prev_hash = str(prev_hash_row[0]) if prev_hash_row is not None else None

        chunk_count = int(
            (
                await self._session.execute(
                    text("SELECT COUNT(*) FROM article_chunks WHERE article_id = :id"),
                    {"id": article_id},
                )
            ).scalar_one()
            or 0
        )
        needs_reindex = (prev_hash != str(target.content_hash)) or (chunk_count == 0)

        await self._session.execute(
            text(
                """
                UPDATE article_versions
                SET status = 'superseded', updated_at = now()
                WHERE article_id = :article_id
                  AND status = 'published'
                  AND id <> :target_vid
                """
            ),
            {"article_id": article_id, "target_vid": target_vid},
        )
        await self._session.execute(
            text(
                """
                UPDATE article_versions
                SET status = 'published',
                    published_by = :publisher_id,
                    published_at = now(),
                    updated_at = now()
                WHERE id = :target_vid
                """
            ),
            {"publisher_id": user_id, "target_vid": target_vid},
        )
        await self._session.execute(
            text(
                """
                UPDATE articles
                SET status = 'published',
                    published_version_id = :target_vid,
                    title = :title,
                    summary = :summary,
                    content = :content,
                    published_at = now(),
                    updated_at = now()
                WHERE id = :article_id
                """
            ),
            {
                "article_id": article_id,
                "target_vid": target_vid,
                "title": str(target.title),
                "summary": target.summary,
                "content": str(target.content),
            },
        )
        await self._session.commit()
        article = await self._fetch_hydrated_article(article_id, version_id=target_vid)
        return article, needs_reindex, str(target_vid)

    async def unpublish_article(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        article_id: UUID,
    ) -> ArticleResponse:
        org_id, _, _, _ = await self._get_article_meta(article_id)
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, org_id
        )
        await self._session.execute(
            text(
                """
                UPDATE articles
                SET status = 'archived',
                    published_version_id = NULL,
                    updated_at = now()
                WHERE id = :id
                """
            ),
            {"id": article_id},
        )
        await self._session.execute(
            text("DELETE FROM article_chunks WHERE article_id = :id"),
            {"id": article_id},
        )
        await self._session.commit()
        return await self._fetch_hydrated_article(article_id)
