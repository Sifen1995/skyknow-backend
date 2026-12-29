from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.composition.identity import get_current_user, get_tenant_context
from app.composition.knowledge_base import get_feedback_repository
from app.main import app
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import Permission
from app.modules.knowledge_base.application.dtos import (
    ArticleFeedbackListResponse,
    ArticleFeedbackResponse,
)
from app.modules.knowledge_base.application.errors import (
    BadRequestError,
    ConflictError,
)
from app.modules.knowledge_base.infrastructure.feedback_repository import (
    SqlAlchemyFeedbackRepository,
)


def _make_user(
    *, role_name: str, permissions: list[str], org_unit_id: UUID | None = None
) -> CurrentUserContext:
    return CurrentUserContext(
        user_id=uuid4(),
        email=f"{role_name}@example.com",
        name=role_name.title(),
        role_name=role_name,
        organisation_unit_id=org_unit_id or uuid4(),
        onboarding_required=False,
        status="active",
        permissions=frozenset(permissions),
    )


def _make_feedback_row(
    *,
    feedback_id: UUID,
    article_id: UUID,
    version_id: UUID,
    submitted_by: UUID,
    status: str = "open",
    is_helpful: bool = False,
    resolved_by: UUID | None = None,
    resolved_in_version_id: UUID | None = None,
) -> SimpleNamespace:
    now = datetime.now(UTC)
    return SimpleNamespace(
        id=feedback_id,
        article_id=article_id,
        article_title="Network Playbook",
        article_slug="network-playbook",
        article_version_id=version_id,
        version_number=1,
        organisation_unit_id=uuid4(),
        organisation_unit_name="Digital Banking",
        submitted_by=submitted_by,
        submitted_by_name="Viewer One",
        is_helpful=is_helpful,
        reason_tag="outdated",
        comment="Needs updated steps.",
        status=status,
        resolved_by=resolved_by,
        resolved_by_name="Author One" if resolved_by else None,
        resolved_in_version_id=resolved_in_version_id,
        resolved_in_version_number=2 if resolved_in_version_id else None,
        created_at=now,
        resolved_at=now if resolved_by else None,
    )


@pytest.mark.asyncio
async def test_submit_feedback_blocks_draft_and_duplicate_open_but_allows_after_resolved() -> (
    None
):
    article_id = uuid4()
    version_id = uuid4()
    user_id = uuid4()
    org_unit_id = uuid4()
    feedback_id = uuid4()

    db = AsyncMock()
    repo = SqlAlchemyFeedbackRepository(db)

    with patch(
        "app.modules.knowledge_base.infrastructure.feedback_repository.assert_org_unit_in_scope",
        new=AsyncMock(),
    ):
        # 1. Draft article -> ConflictError
        draft_res = MagicMock()
        draft_res.first.return_value = SimpleNamespace(
            organisation_unit_id=org_unit_id,
            status="draft",
            published_version_id=None,
        )
        db.execute.return_value = draft_res
        with pytest.raises(ConflictError, match="published"):
            await repo.submit_feedback(
                role_name="viewer",
                user_org_unit_id=org_unit_id,
                user_id=user_id,
                article_id=article_id,
                is_helpful=False,
                reason_tag="outdated",
                comment="Still draft",
            )

        # 2. Existing open feedback -> ConflictError
        pub_res = MagicMock()
        pub_res.first.return_value = SimpleNamespace(
            organisation_unit_id=org_unit_id,
            status="published",
            published_version_id=version_id,
        )
        existing_open_res = MagicMock()
        existing_open_res.first.return_value = SimpleNamespace(id=feedback_id)
        db.execute.side_effect = [pub_res, existing_open_res]
        with pytest.raises(ConflictError, match="open feedback"):
            await repo.submit_feedback(
                role_name="viewer",
                user_org_unit_id=org_unit_id,
                user_id=user_id,
                article_id=article_id,
                is_helpful=False,
                reason_tag="unclear",
                comment="Second while open",
            )

        # 3. After previous feedback is resolved (no open row) -> succeeds
        no_open_res = MagicMock()
        no_open_res.first.return_value = None
        insert_res = MagicMock()
        insert_res.scalar_one.return_value = feedback_id
        hydrated_res = MagicMock()
        hydrated_res.first.return_value = _make_feedback_row(
            feedback_id=feedback_id,
            article_id=article_id,
            version_id=version_id,
            submitted_by=user_id,
            status="open",
        )
        db.execute.side_effect = [pub_res, no_open_res, insert_res, hydrated_res]

        created = await repo.submit_feedback(
            role_name="viewer",
            user_org_unit_id=org_unit_id,
            user_id=user_id,
            article_id=article_id,
            is_helpful=False,
            reason_tag="outdated",
            comment="Follow-up after fix",
        )
        assert created.id == feedback_id
        assert created.article_version_id == version_id
        assert created.status == "open"
        db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_feedback_validates_resolved_in_version_belongs_to_article() -> (
    None
):
    article_id = uuid4()
    feedback_id = uuid4()
    other_version_id = uuid4()
    org_unit_id = uuid4()
    author_id = uuid4()

    db = AsyncMock()
    repo = SqlAlchemyFeedbackRepository(db)

    article_res = MagicMock()
    article_res.first.return_value = SimpleNamespace(organisation_unit_id=org_unit_id)
    fb_res = MagicMock()
    fb_res.first.return_value = SimpleNamespace(id=feedback_id)
    ver_res = MagicMock()
    ver_res.first.return_value = None
    db.execute.side_effect = [article_res, fb_res, ver_res]

    with (
        patch(
            "app.modules.knowledge_base.infrastructure.feedback_repository.assert_org_unit_in_scope",
            new=AsyncMock(),
        ),
        pytest.raises(BadRequestError, match="resolved_in_version_id"),
    ):
        await repo.update_feedback_status(
            role_name="author",
            user_org_unit_id=org_unit_id,
            user_id=author_id,
            article_id=article_id,
            feedback_id=feedback_id,
            status="resolved",
            resolved_in_version_id=other_version_id,
        )


@pytest.mark.asyncio
async def test_feedback_inbox_route_defaults_to_authored_by_me_and_blocks_viewer() -> (
    None
):
    mock_repo = AsyncMock()
    mock_repo.list_feedback_inbox.return_value = ArticleFeedbackListResponse(
        items=[], total=0, page=1, page_size=20
    )
    mock_ctx = SimpleNamespace(schema_name="tenant_cbe", session=AsyncMock())

    app.dependency_overrides[get_tenant_context] = lambda: mock_ctx
    app.dependency_overrides[get_feedback_repository] = lambda: mock_repo

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Viewer cannot read feedback inbox
            viewer = _make_user(
                role_name="viewer", permissions=[Permission.ARTICLE_READ.value]
            )
            app.dependency_overrides[get_current_user] = lambda: viewer
            resp = await client.get("/api/v1/articles/feedback")
            assert resp.status_code == 403

            # Author gets feedback inbox (not swallowed by /{article_id})
            author = _make_user(
                role_name="author",
                permissions=[
                    Permission.ARTICLE_READ.value,
                    Permission.ARTICLE_CREATE.value,
                    Permission.ARTICLE_EDIT.value,
                ],
            )
            app.dependency_overrides[get_current_user] = lambda: author
            resp = await client.get("/api/v1/articles/feedback")
            assert resp.status_code == 200
            kwargs = mock_repo.list_feedback_inbox.await_args.kwargs
            assert kwargs["authored_by_me"] is True
            assert kwargs["feedback_status"] == "open"
            assert kwargs["user_id"] == author.user_id

            # Viewer CAN submit feedback on a published article
            article_id = uuid4()
            version_id = uuid4()
            mock_repo.submit_feedback.return_value = ArticleFeedbackResponse(
                id=uuid4(),
                article_id=article_id,
                article_version_id=version_id,
                submitted_by=viewer.user_id,
                is_helpful=False,
                reason_tag="incorrect",
                comment="Wrong figure",
                status="open",
                created_at=datetime.now(UTC),
            )
            app.dependency_overrides[get_current_user] = lambda: viewer
            resp = await client.post(
                f"/api/v1/articles/{article_id}/feedback",
                json={
                    "is_helpful": False,
                    "reason_tag": "incorrect",
                    "comment": "Wrong figure",
                },
            )
            assert resp.status_code == 201
            assert resp.json()["status"] == "open"
    finally:
        app.dependency_overrides.clear()
