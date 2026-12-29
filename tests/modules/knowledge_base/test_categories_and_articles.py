from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.composition.identity import (
    TenantContext,
    get_current_user,
    get_tenant_context,
)
from app.composition.redis import get_arq_redis
from app.main import app
from app.modules.identity.application.dtos import CurrentUserContext
from app.modules.identity.permissions import ROLE_PERMISSIONS
from app.routers.security import require_trusted_origin


@pytest.fixture(autouse=True)
def _mock_audit_events() -> object:
    with patch("app.routers.knowledge_base.record_audit_event", new=AsyncMock()):
        yield


def _user_ctx(role_name: str, org_unit_id: UUID) -> CurrentUserContext:
    perms = frozenset(p.value for p in ROLE_PERMISSIONS[role_name])
    return CurrentUserContext(
        user_id=uuid4(),
        email=f"{role_name}@cbe.et",
        name=role_name.title(),
        role_name=role_name,
        organisation_unit_id=org_unit_id,
        onboarding_required=False,
        status="active",
        permissions=perms,
    )


def _category_row(cat_id: UUID, org_id: UUID, name: str = "Playbooks") -> MagicMock:
    now = datetime.now(UTC)
    row = MagicMock()
    row.id = cat_id
    row.name = name
    row.slug = name.lower().replace(" ", "-")
    row.description = "Desc"
    row.parent_id = None
    row.organisation_unit_id = org_id
    row.organisation_unit_name = "Digital Banking"
    row.organisation_unit_path = "root.digital_banking"
    row.article_count = 0
    row.created_by = uuid4()
    row.created_at = now
    row.updated_at = now
    return row


def _article_row(
    article_id: UUID,
    org_id: UUID,
    cat_id: UUID,
    author_id: UUID,
    *,
    status_val: str = "published",
    published_vid: UUID | None = None,
    latest_vid: UUID | None = None,
    latest_num: int = 1,
    latest_status: str = "published",
) -> MagicMock:
    now = datetime.now(UTC)
    row = MagicMock()
    row.id = article_id
    row.title = "Digital Banking SOP"
    row.slug = "digital-banking-sop"
    row.summary = "Summary"
    row.content = "# Content"
    row.status = status_val
    row.category_id = cat_id
    row.category_name = "Playbooks"
    row.organisation_unit_id = org_id
    row.organisation_unit_name = "Digital Banking"
    row.organisation_unit_path = "root.digital_banking"
    row.author_id = author_id
    row.author_name = "Author"
    row.published_version_id = published_vid
    row.published_version_number = 1 if published_vid else None
    row.latest_version_id = latest_vid or published_vid or uuid4()
    row.latest_version_number = latest_num
    row.latest_version_status = latest_status
    row.published_at = now if published_vid else None
    row.created_at = now
    row.updated_at = now
    return row


def _version_row(
    version_id: UUID,
    article_id: UUID,
    author_id: UUID,
    *,
    version_number: int = 1,
    status_val: str = "published",
    title: str = "Digital Banking SOP",
    content: str = "# Content",
) -> MagicMock:
    now = datetime.now(UTC)
    row = MagicMock()
    row.id = version_id
    row.article_id = article_id
    row.version_number = version_number
    row.title = title
    row.summary = "Summary"
    row.content = content
    row.content_hash = "abc123"
    row.status = status_val
    row.change_note = None
    row.created_by = author_id
    row.created_by_name = "Author"
    row.reviewed_by = None
    row.reviewed_by_name = None
    row.reviewed_at = None
    row.review_note = None
    row.published_by = author_id if status_val == "published" else None
    row.published_by_name = "Publisher" if status_val == "published" else None
    row.published_at = now if status_val == "published" else None
    row.created_at = now
    row.updated_at = now
    return row


def test_category_crud_conflict_and_reassign_delete() -> None:
    digital_org = uuid4()
    cat_id = uuid4()
    target_cat_id = uuid4()
    mock_session = AsyncMock()
    publisher = _user_ctx("publisher", digital_org)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: publisher
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )

    try:
        client = TestClient(app)

        # POST /api/v1/categories -> 201
        cte_res = MagicMock()
        cte_res.all.return_value = [(digital_org,)]
        org_ok = MagicMock()
        org_ok.first.return_value = (1,)
        no_dup = MagicMock()
        no_dup.first.return_value = None
        ins_res = MagicMock()
        ins_row = MagicMock()
        ins_row.id = cat_id
        ins_res.first.return_value = ins_row
        hydrated = MagicMock()
        hydrated.first.return_value = _category_row(cat_id, digital_org)
        mock_session.execute.side_effect = [
            cte_res,
            org_ok,
            no_dup,
            ins_res,
            hydrated,
        ]

        resp = client.post(
            "/api/v1/categories",
            json={"name": "Playbooks", "organisation_unit_id": str(digital_org)},
        )
        assert resp.status_code == 201
        assert resp.json()["slug"] == "playbooks"

        # DELETE without reassign when linked articles > 0 -> 409
        cat_lookup = MagicMock()
        cat_lookup.first.return_value = MagicMock(
            id=cat_id, organisation_unit_id=digital_org
        )
        linked_res = MagicMock()
        linked_res.scalar_one.return_value = 3
        mock_session.execute.side_effect = [cat_lookup, cte_res, linked_res]
        del_conflict = client.delete(f"/api/v1/categories/{cat_id}")
        assert del_conflict.status_code == 409

        # DELETE with reassign_to_category_id -> 204
        target_lookup = MagicMock()
        target_lookup.first.return_value = MagicMock(
            id=target_cat_id, organisation_unit_id=digital_org
        )
        mock_session.execute.side_effect = [
            cat_lookup,
            cte_res,
            linked_res,
            target_lookup,
            cte_res,
            MagicMock(),
            MagicMock(),
        ]
        del_ok = client.delete(
            f"/api/v1/categories/{cat_id}?reassign_to_category_id={target_cat_id}"
        )
        assert del_ok.status_code == 204
    finally:
        app.dependency_overrides.clear()


def test_org_unit_isolation_and_viewer_isolation() -> None:
    digital_org = uuid4()
    credit_org = uuid4()
    cat_id = uuid4()
    article_id = uuid4()
    v1_id = uuid4()
    v2_id = uuid4()

    mock_session = AsyncMock()
    author = _user_ctx("author", digital_org)
    viewer = _user_ctx("viewer", digital_org)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )

    try:
        client = TestClient(app)

        # Author scoped to Digital Banking cannot create in Credit & Risk -> 403
        app.dependency_overrides[get_current_user] = lambda: author
        cte_digital = MagicMock()
        cte_digital.all.return_value = [(digital_org,)]
        mock_session.execute.side_effect = [cte_digital]
        forbidden_create = client.post(
            "/api/v1/articles",
            json={
                "title": "Credit Policy",
                "content": "# Credit",
                "organisation_unit_id": str(credit_org),
                "category_id": str(cat_id),
            },
        )
        assert forbidden_create.status_code == 403

        # Viewer requesting non-published draft version_id -> 403
        app.dependency_overrides[get_current_user] = lambda: viewer
        art_meta = MagicMock()
        art_meta.first.return_value = MagicMock(
            organisation_unit_id=digital_org,
            author_id=author.user_id,
            published_version_id=v1_id,
            status="published",
        )
        hydrated_art = MagicMock()
        hydrated_art.first.return_value = _article_row(
            article_id,
            digital_org,
            cat_id,
            author.user_id,
            status_val="published",
            published_vid=v1_id,
            latest_vid=v2_id,
            latest_num=2,
            latest_status="draft",
        )
        mock_session.execute.side_effect = [art_meta, cte_digital, hydrated_art]
        viewer_draft_resp = client.get(
            f"/api/v1/articles/{article_id}?version_id={v2_id}"
        )
        assert viewer_draft_resp.status_code == 403

        # Viewer requesting published article without version_id gets v1
        v1_res = MagicMock()
        v1_res.first.return_value = _version_row(
            v1_id, article_id, author.user_id, version_number=1, status_val="published"
        )
        mock_session.execute.side_effect = [
            art_meta,
            cte_digital,
            hydrated_art,
            v1_res,
        ]
        viewer_ok = client.get(f"/api/v1/articles/{article_id}")
        assert viewer_ok.status_code == 200
        assert viewer_ok.json()["active_version"]["id"] == str(v1_id)
    finally:
        app.dependency_overrides.clear()


def test_immutable_versioning_publish_and_unpublish() -> None:
    digital_org = uuid4()
    cat_id = uuid4()
    article_id = uuid4()
    v1_id = uuid4()
    v2_id = uuid4()

    mock_session = AsyncMock()
    mock_arq = AsyncMock()
    admin = _user_ctx("admin", digital_org)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )
    app.dependency_overrides[get_arq_redis] = lambda: mock_arq

    try:
        client = TestClient(app)

        # 1. PATCH published article creates v2 draft without touching published_version_id
        art_meta = MagicMock()
        art_meta.first.return_value = MagicMock(
            organisation_unit_id=digital_org,
            author_id=admin.user_id,
            published_version_id=v1_id,
            status="published",
        )
        art_fields = MagicMock()
        art_fields.one.return_value = MagicMock(
            title="SOP v1",
            summary="Summary",
            content="# v1",
            category_id=cat_id,
            organisation_unit_id=digital_org,
        )
        latest_pub = MagicMock()
        latest_pub.first.return_value = MagicMock(
            id=v1_id,
            version_number=1,
            title="SOP v1",
            summary="Summary",
            content="# v1",
            status="published",
            change_note=None,
        )
        hydrated_v2 = MagicMock()
        hydrated_v2.first.return_value = _article_row(
            article_id,
            digital_org,
            cat_id,
            admin.user_id,
            status_val="published",
            published_vid=v1_id,
            latest_vid=v2_id,
            latest_num=2,
            latest_status="draft",
        )
        v2_res = MagicMock()
        v2_res.first.return_value = _version_row(
            v2_id,
            article_id,
            admin.user_id,
            version_number=2,
            status_val="draft",
            title="SOP v2",
            content="# v2",
        )
        mock_session.execute.side_effect = [
            art_meta,
            art_fields,
            latest_pub,
            MagicMock(),  # INSERT v2
            hydrated_v2,
            v2_res,
        ]
        patch_resp = client.patch(
            f"/api/v1/articles/{article_id}",
            json={"title": "SOP v2", "content": "# v2"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["published_version_id"] == str(v1_id)
        assert patch_resp.json()["latest_version_number"] == 2
        assert patch_resp.json()["latest_version_status"] == "draft"

        # 2. POST publish enqueues Arq index_article when content_hash changed
        target_v2 = MagicMock()
        target_v2.first.return_value = MagicMock(
            id=v2_id,
            title="SOP v2",
            summary="Summary",
            content="# v2",
            content_hash="new-hash",
            status="approved",
        )
        prev_hash = MagicMock()
        prev_hash.first.return_value = ("old-hash",)
        chunks_cnt = MagicMock()
        chunks_cnt.scalar_one.return_value = 3
        hydrated_pub_v2 = MagicMock()
        hydrated_pub_v2.first.return_value = _article_row(
            article_id,
            digital_org,
            cat_id,
            admin.user_id,
            status_val="published",
            published_vid=v2_id,
            latest_vid=v2_id,
            latest_num=2,
            latest_status="published",
        )
        v2_pub_res = MagicMock()
        v2_pub_res.first.return_value = _version_row(
            v2_id,
            article_id,
            admin.user_id,
            version_number=2,
            status_val="published",
            title="SOP v2",
            content="# v2",
        )
        mock_session.execute.side_effect = [
            art_meta,
            target_v2,
            prev_hash,
            chunks_cnt,
            MagicMock(),  # supersede v1
            MagicMock(),  # publish v2
            MagicMock(),  # update article
            hydrated_pub_v2,
            v2_pub_res,
        ]
        pub_resp = client.post(f"/api/v1/articles/{article_id}/publish")
        assert pub_resp.status_code == 200
        assert pub_resp.json()["indexing_queued"] is True
        mock_arq.enqueue_job.assert_awaited_once()
        enq_args, enq_kwargs = mock_arq.enqueue_job.call_args
        assert enq_args[0] == "index_article"
        assert enq_kwargs["tenant_schema"] == "tenant_cbe"
        assert enq_kwargs["article_id"] == str(article_id)

        # 3. POST unpublish clears published_version_id and deletes article_chunks
        hydrated_arch = MagicMock()
        hydrated_arch.first.return_value = _article_row(
            article_id,
            digital_org,
            cat_id,
            admin.user_id,
            status_val="archived",
            published_vid=None,
            latest_vid=v2_id,
            latest_num=2,
            latest_status="published",
        )
        mock_session.execute.side_effect = [
            art_meta,
            MagicMock(),  # UPDATE articles archived
            MagicMock(),  # DELETE FROM article_chunks
            hydrated_arch,
            v2_pub_res,
        ]
        unpub_resp = client.post(f"/api/v1/articles/{article_id}/unpublish")
        assert unpub_resp.status_code == 200
        assert unpub_resp.json()["status"] == "archived"
        executed_sql = "\n".join(
            str(c.args[0]) for c in mock_session.execute.call_args_list
        )
        assert "DELETE FROM article_chunks" in executed_sql
    finally:
        app.dependency_overrides.clear()


def test_three_step_governance_workflow_and_tamper_protection() -> None:
    digital_org = uuid4()
    cat_id = uuid4()
    article_id = uuid4()
    v1_id = uuid4()

    mock_session = AsyncMock()
    mock_arq = AsyncMock()
    author = _user_ctx("author", digital_org)
    reviewer = _user_ctx("reviewer", digital_org)
    publisher = _user_ctx("publisher", digital_org)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )
    app.dependency_overrides[get_arq_redis] = lambda: mock_arq

    art_meta = MagicMock()
    art_meta.first.return_value = MagicMock(
        organisation_unit_id=digital_org,
        author_id=author.user_id,
        published_version_id=None,
        status="draft",
    )
    cte_digital = MagicMock()
    cte_digital.all.return_value = [(digital_org,)]

    try:
        client = TestClient(app)

        # 1. Publisher cannot publish a draft -> 409 Conflict
        app.dependency_overrides[get_current_user] = lambda: publisher
        draft_v1 = MagicMock()
        draft_v1.first.return_value = MagicMock(
            id=v1_id,
            title="SOP",
            summary="Summary",
            content="# Body",
            content_hash="h1",
            status="draft",
        )
        mock_session.execute.side_effect = [art_meta, cte_digital, draft_v1]
        pub_draft = client.post(f"/api/v1/articles/{article_id}/publish")
        assert pub_draft.status_code == 409
        assert "approved" in pub_draft.json()["error"]["message"].lower()

        # 2. Author cannot PATCH a version that is in_review or approved -> 409 Conflict
        app.dependency_overrides[get_current_user] = lambda: author
        art_fields = MagicMock()
        art_fields.one.return_value = MagicMock(
            title="SOP",
            summary="Summary",
            content="# Body",
            category_id=cat_id,
            organisation_unit_id=digital_org,
        )
        in_review_v1 = MagicMock()
        in_review_v1.first.return_value = MagicMock(
            id=v1_id,
            version_number=1,
            title="SOP",
            summary="Summary",
            content="# Body",
            status="in_review",
            change_note=None,
        )
        mock_session.execute.side_effect = [
            art_meta,
            cte_digital,
            art_fields,
            in_review_v1,
        ]
        tamper_resp = client.patch(
            f"/api/v1/articles/{article_id}",
            json={"content": "# Tampered"},
        )
        assert tamper_resp.status_code == 409

        # 3. Reviewer approves in_review v1 -> 200 OK with status=approved
        app.dependency_overrides[get_current_user] = lambda: reviewer
        hydrated_approved = MagicMock()
        hydrated_approved.first.return_value = _article_row(
            article_id,
            digital_org,
            cat_id,
            author.user_id,
            status_val="approved",
            published_vid=None,
            latest_vid=v1_id,
            latest_num=1,
            latest_status="approved",
        )
        v1_approved_res = MagicMock()
        v1_approved_res.first.return_value = _version_row(
            v1_id,
            article_id,
            author.user_id,
            version_number=1,
            status_val="approved",
        )
        mock_session.execute.side_effect = [
            art_meta,
            cte_digital,
            in_review_v1,
            MagicMock(),  # UPDATE article_versions -> approved
            MagicMock(),  # UPDATE articles -> approved
            hydrated_approved,
            v1_approved_res,
        ]
        approve_resp = client.post(
            f"/api/v1/articles/{article_id}/approve",
            json={"review_note": "Looks good"},
        )
        assert approve_resp.status_code == 200
        assert approve_resp.json()["latest_version_status"] == "approved"

        # 4. Publisher lists GET /api/v1/articles?status=approved -> includes lv.status='approved'
        app.dependency_overrides[get_current_user] = lambda: publisher
        cnt_res = MagicMock()
        cnt_res.scalar_one.return_value = 1
        list_res = MagicMock()
        list_res.all.return_value = [hydrated_approved.first.return_value]
        mock_session.execute.side_effect = [cte_digital, cnt_res, list_res]
        pub_list = client.get("/api/v1/articles?status=approved")
        assert pub_list.status_code == 200
        assert len(pub_list.json()["items"]) == 1
        stmt = mock_session.execute.call_args_list[-1].args[0]
        list_sql = str(stmt)
        assert "lv.status = :status_" in list_sql
        assert "approved" in stmt.compile().params.values()
    finally:
        app.dependency_overrides.clear()


def test_review_queue_isolation_and_v2_updates() -> None:
    digital_org = uuid4()
    credit_org = uuid4()
    cat_id = uuid4()
    art_v1_id = uuid4()
    art_v2_id = uuid4()
    ver_1_id = uuid4()
    ver_2_id = uuid4()
    now = datetime.now(UTC)

    mock_session = AsyncMock()
    author = _user_ctx("author", digital_org)
    viewer = _user_ctx("viewer", digital_org)
    reviewer = _user_ctx("reviewer", digital_org)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )

    try:
        client = TestClient(app)

        # 1. Viewer and Author without article:review -> 403 Forbidden
        app.dependency_overrides[get_current_user] = lambda: viewer
        assert client.get("/api/v1/articles/review-queue").status_code == 403
        app.dependency_overrides[get_current_user] = lambda: author
        assert client.get("/api/v1/articles/review-queue").status_code == 403

        # 2. Digital Banking reviewer requesting Credit & Risk -> 403 Forbidden
        app.dependency_overrides[get_current_user] = lambda: reviewer
        org_ok = MagicMock()
        org_ok.first.return_value = (1,)
        cte_digital = MagicMock()
        cte_digital.all.return_value = [(digital_org,)]
        mock_session.execute.side_effect = [org_ok, cte_digital]
        cross_dept = client.get(
            f"/api/v1/articles/review-queue?organisation_unit_id={credit_org}"
        )
        assert cross_dept.status_code == 403

        # 3. Digital Banking reviewer sees both v1 and v2 (is_update=True) in_review items
        cnt_res = MagicMock()
        cnt_res.scalar_one.return_value = 2
        row_v1 = MagicMock(
            article_id=art_v1_id,
            slug="new-sop",
            published_version_id=None,
            published_version_number=None,
            version_id=ver_1_id,
            version_number=1,
            title="New SOP",
            summary="v1 summary",
            change_note="Initial draft",
            submitted_by_id=author.user_id,
            submitted_by_name="Author",
            submitted_at=now,
            organisation_unit_id=digital_org,
            organisation_unit_name="Digital Banking",
            organisation_unit_path="root.digital_banking",
            category_id=cat_id,
            category_name="Playbooks",
        )
        row_v2 = MagicMock(
            article_id=art_v2_id,
            slug="live-sop",
            published_version_id=uuid4(),
            published_version_number=1,
            version_id=ver_2_id,
            version_number=2,
            title="Live SOP v2",
            summary="v2 summary",
            change_note="Updated SLA",
            submitted_by_id=author.user_id,
            submitted_by_name="Author",
            submitted_at=now,
            organisation_unit_id=digital_org,
            organisation_unit_name="Digital Banking",
            organisation_unit_path="root.digital_banking",
            category_id=cat_id,
            category_name="Playbooks",
        )
        list_res = MagicMock()
        list_res.all.return_value = [row_v2, row_v1]
        mock_session.execute.side_effect = [org_ok, cte_digital, cnt_res, list_res]
        ok_resp = client.get(
            f"/api/v1/articles/review-queue?organisation_unit_id={digital_org}"
        )
        assert ok_resp.status_code == 200
        data = ok_resp.json()
        assert data["total"] == 2
        assert data["items"][0]["is_update"] is True
        assert data["items"][0]["published_version_number"] == 1
        assert data["items"][1]["is_update"] is False
    finally:
        app.dependency_overrides.clear()


def test_created_by_me_includes_version_contributors() -> None:
    digital_org = uuid4()
    cat_id = uuid4()
    article_id = uuid4()
    v1_id = uuid4()
    v2_id = uuid4()
    original_author_id = uuid4()
    mock_session = AsyncMock()
    contributor = _user_ctx("author", digital_org)

    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: contributor
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        subdomain="cbe", schema_name="tenant_cbe", session=mock_session
    )

    try:
        client = TestClient(app)
        cte_digital = MagicMock()
        cte_digital.all.return_value = [(digital_org,)]
        cnt_res = MagicMock()
        cnt_res.scalar_one.return_value = 1
        list_res = MagicMock()
        list_res.all.return_value = [
            _article_row(
                article_id,
                digital_org,
                cat_id,
                original_author_id,
                status_val="published",
                published_vid=v1_id,
                latest_vid=v2_id,
                latest_num=2,
                latest_status="in_review",
            )
        ]
        mock_session.execute.side_effect = [cte_digital, cnt_res, list_res]

        resp = client.get("/api/v1/articles?created_by_me=true")
        assert resp.status_code == 200
        assert resp.json()["total"] == 1
        stmt = mock_session.execute.call_args_list[-1].args[0]
        list_sql = str(stmt)
        assert "article_versions AS av_me" in list_sql
        assert "av_me.created_by = :created_by_" in list_sql
        assert contributor.user_id in stmt.compile().params.values()
    finally:
        app.dependency_overrides.clear()
