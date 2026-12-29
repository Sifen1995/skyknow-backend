from typing import Any
from uuid import UUID

from sqlalchemy import String, and_, cast, column, func, or_, select, table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge_base.application.dtos import CategoryResponse
from app.modules.knowledge_base.application.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.modules.knowledge_base.infrastructure.ingestion_service import slugify
from app.modules.knowledge_base.infrastructure.scope_repository import (
    assert_org_unit_in_scope,
    get_accessible_org_unit_ids,
)

_cat_tbl = table(
    "categories",
    column("id"),
    column("name"),
    column("slug"),
    column("description"),
    column("parent_id"),
    column("organisation_unit_id"),
    column("created_by"),
    column("created_at"),
    column("updated_at"),
).alias("c")
_ou_tbl = table(
    "organisation_units", column("id"), column("name"), column("path")
).alias("ou")
_art_tbl = table(
    "articles",
    column("id"),
    column("category_id"),
    column("status"),
    column("published_version_id"),
).alias("a")


def _categories_select_stmt(*, published_only: bool) -> Any:
    count_conds: list[Any] = [_art_tbl.c.category_id == _cat_tbl.c.id]
    if published_only:
        count_conds.append(_art_tbl.c.status == "published")
        count_conds.append(_art_tbl.c.published_version_id.is_not(None))
    article_count_subq = (
        select(func.count())
        .select_from(_art_tbl)
        .where(and_(*count_conds))
        .correlate(_cat_tbl)
        .scalar_subquery()
        .label("article_count")
    )
    return select(
        _cat_tbl.c.id,
        _cat_tbl.c.name,
        _cat_tbl.c.slug,
        _cat_tbl.c.description,
        _cat_tbl.c.parent_id,
        _cat_tbl.c.organisation_unit_id,
        _ou_tbl.c.name.label("organisation_unit_name"),
        cast(_ou_tbl.c.path, String).label("organisation_unit_path"),
        _cat_tbl.c.created_by,
        _cat_tbl.c.created_at,
        _cat_tbl.c.updated_at,
        article_count_subq,
    ).select_from(
        _cat_tbl.outerjoin(_ou_tbl, _ou_tbl.c.id == _cat_tbl.c.organisation_unit_id)
    )


def _row_to_category(row: Any) -> CategoryResponse:
    return CategoryResponse(
        id=row.id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        parent_id=row.parent_id,
        organisation_unit_id=row.organisation_unit_id,
        organisation_unit_name=row.organisation_unit_name,
        organisation_unit_path=row.organisation_unit_path,
        article_count=int(row.article_count or 0),
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAlchemyCategoryRepository:
    """SQLAlchemy adapter for tenant-scoped category persistence."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _fetch_hydrated_category(
        self, category_id: UUID, *, published_only: bool
    ) -> CategoryResponse:
        stmt = _categories_select_stmt(published_only=published_only).where(
            _cat_tbl.c.id == category_id
        )
        row = (await self._session.execute(stmt)).first()
        if row is None:
            raise NotFoundError(f"Category '{category_id}' was not found.")
        return _row_to_category(row)

    async def _ensure_category_unique(
        self,
        *,
        organisation_unit_id: UUID,
        name: str,
        slug: str,
        exclude_id: UUID | None = None,
    ) -> None:
        dup = (
            await self._session.execute(
                text(
                    """
                    SELECT id FROM categories
                    WHERE (CAST(:exclude_id AS uuid) IS NULL OR id <> CAST(:exclude_id AS uuid))
                      AND (
                        slug = :slug
                        OR (
                            organisation_unit_id = :org_unit_id
                            AND LOWER(btrim(name)) = LOWER(btrim(:name))
                        )
                      )
                    LIMIT 1
                    """
                ),
                {
                    "exclude_id": exclude_id,
                    "slug": slug,
                    "org_unit_id": organisation_unit_id,
                    "name": name,
                },
            )
        ).first()
        if dup is not None:
            raise ConflictError(
                f"A category with name '{name}' or slug '{slug}' already exists."
            )

    async def list_categories(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        published_only: bool,
        organisation_unit_id: UUID | None = None,
        search: str | None = None,
    ) -> list[CategoryResponse]:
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
            return []

        conditions: list[Any] = []
        if allowed_ids is not None:
            conditions.append(_cat_tbl.c.organisation_unit_id.in_(allowed_ids))
        if organisation_unit_id is not None:
            conditions.append(_cat_tbl.c.organisation_unit_id == organisation_unit_id)
        if search is not None and search.strip():
            pattern = f"%{search.strip()}%"
            conditions.append(
                or_(_cat_tbl.c.name.ilike(pattern), _cat_tbl.c.slug.ilike(pattern))
            )

        stmt = _categories_select_stmt(published_only=published_only)
        if conditions:
            stmt = stmt.where(and_(*conditions))
        stmt = stmt.order_by(_cat_tbl.c.name.asc())
        rows = (await self._session.execute(stmt)).all()
        return [_row_to_category(r) for r in rows]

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
    ) -> CategoryResponse:
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, organisation_unit_id
        )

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

        if parent_id is not None:
            parent_exists = (
                await self._session.execute(
                    text("SELECT 1 FROM categories WHERE id = :id"),
                    {"id": parent_id},
                )
            ).first()
            if parent_exists is None:
                raise NotFoundError(f"Parent category '{parent_id}' was not found.")

        resolved_slug = slugify(slug or name, max_length=160, default="category")
        await self._ensure_category_unique(
            organisation_unit_id=organisation_unit_id,
            name=name,
            slug=resolved_slug,
        )

        try:
            inserted = (
                await self._session.execute(
                    text(
                        """
                        INSERT INTO categories (
                            name, slug, description, parent_id, organisation_unit_id, created_by
                        )
                        VALUES (
                            :name, :slug, :description, :parent_id, :org_unit_id, :created_by
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "name": name,
                        "slug": resolved_slug,
                        "description": description,
                        "parent_id": parent_id,
                        "org_unit_id": organisation_unit_id,
                        "created_by": user_id,
                    },
                )
            ).first()
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"A category with name '{name}' or slug '{resolved_slug}' already exists."
            ) from exc

        assert inserted is not None
        category_id = (
            inserted.id if isinstance(inserted.id, UUID) else UUID(str(inserted.id))
        )
        return await self._fetch_hydrated_category(category_id, published_only=False)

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
    ) -> CategoryResponse:
        existing = (
            await self._session.execute(
                text(
                    """
                    SELECT id, name, slug, description, parent_id, organisation_unit_id
                    FROM categories
                    WHERE id = :id
                    """
                ),
                {"id": category_id},
            )
        ).first()
        if existing is None:
            raise NotFoundError(f"Category '{category_id}' was not found.")

        current_org_id = (
            existing.organisation_unit_id
            if isinstance(existing.organisation_unit_id, UUID)
            else UUID(str(existing.organisation_unit_id))
        )
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, current_org_id
        )

        new_org_id = (
            organisation_unit_id
            if "organisation_unit_id" in fields_set and organisation_unit_id is not None
            else current_org_id
        )
        if new_org_id != current_org_id:
            await assert_org_unit_in_scope(
                self._session, role_name, user_org_unit_id, new_org_id
            )
            org_exists = (
                await self._session.execute(
                    text("SELECT 1 FROM organisation_units WHERE id = :id"),
                    {"id": new_org_id},
                )
            ).first()
            if org_exists is None:
                raise NotFoundError(f"Organisation unit '{new_org_id}' was not found.")

        new_name = (
            name if "name" in fields_set and name is not None else str(existing.name)
        )
        new_slug = (
            slugify(slug, max_length=160, default="category")
            if "slug" in fields_set and slug is not None
            else str(existing.slug)
        )
        new_desc = description if "description" in fields_set else existing.description
        new_parent_id = parent_id if "parent_id" in fields_set else existing.parent_id
        if new_parent_id == category_id:
            raise BadRequestError("A category cannot be its own parent.")

        await self._ensure_category_unique(
            organisation_unit_id=new_org_id,
            name=new_name,
            slug=new_slug,
            exclude_id=category_id,
        )

        try:
            await self._session.execute(
                text(
                    """
                    UPDATE categories
                    SET name = :name,
                        slug = :slug,
                        description = :description,
                        parent_id = :parent_id,
                        organisation_unit_id = :org_unit_id,
                        updated_at = now()
                    WHERE id = :id
                    """
                ),
                {
                    "id": category_id,
                    "name": new_name,
                    "slug": new_slug,
                    "description": new_desc,
                    "parent_id": new_parent_id,
                    "org_unit_id": new_org_id,
                },
            )
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                f"A category with name '{new_name}' or slug '{new_slug}' already exists."
            ) from exc

        return await self._fetch_hydrated_category(category_id, published_only=False)

    async def delete_category(
        self,
        *,
        role_name: str,
        user_org_unit_id: UUID | None,
        category_id: UUID,
        reassign_to_category_id: UUID | None = None,
    ) -> None:
        existing = (
            await self._session.execute(
                text("SELECT id, organisation_unit_id FROM categories WHERE id = :id"),
                {"id": category_id},
            )
        ).first()
        if existing is None:
            raise NotFoundError(f"Category '{category_id}' was not found.")

        cat_org_id = (
            existing.organisation_unit_id
            if isinstance(existing.organisation_unit_id, UUID)
            else UUID(str(existing.organisation_unit_id))
        )
        await assert_org_unit_in_scope(
            self._session, role_name, user_org_unit_id, cat_org_id
        )

        linked_count = int(
            (
                await self._session.execute(
                    text("SELECT COUNT(*) FROM articles WHERE category_id = :id"),
                    {"id": category_id},
                )
            ).scalar_one()
            or 0
        )

        if linked_count > 0:
            if reassign_to_category_id is None:
                raise ConflictError(
                    f"Cannot delete category: {linked_count} article(s) are still "
                    "linked to it. Provide reassign_to_category_id to reassign them."
                )
            if reassign_to_category_id == category_id:
                raise BadRequestError(
                    "reassign_to_category_id must differ from the deleted category."
                )
            target = (
                await self._session.execute(
                    text(
                        "SELECT id, organisation_unit_id FROM categories WHERE id = :id"
                    ),
                    {"id": reassign_to_category_id},
                )
            ).first()
            if target is None:
                raise NotFoundError(
                    f"Target category '{reassign_to_category_id}' was not found."
                )
            target_org_id = (
                target.organisation_unit_id
                if isinstance(target.organisation_unit_id, UUID)
                else UUID(str(target.organisation_unit_id))
            )
            await assert_org_unit_in_scope(
                self._session, role_name, user_org_unit_id, target_org_id
            )
            await self._session.execute(
                text(
                    """
                    UPDATE articles
                    SET category_id = :target_id,
                        updated_at = now()
                    WHERE category_id = :source_id
                    """
                ),
                {"target_id": reassign_to_category_id, "source_id": category_id},
            )

        await self._session.execute(
            text("DELETE FROM categories WHERE id = :id"),
            {"id": category_id},
        )
        await self._session.commit()
