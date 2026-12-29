from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.workers.token_cleanup import cleanup_revoked_refresh_tokens
from app.workers.worker import WorkerSettings


@pytest.mark.asyncio
async def test_cleanup_revoked_refresh_tokens_deletes_public_and_tenants() -> None:
    mock_db = AsyncMock()

    @asynccontextmanager
    async def _nested():
        yield

    mock_db.begin_nested = MagicMock(side_effect=lambda: _nested())

    sa_del_res = MagicMock()
    sa_del_res.all.return_value = [(uuid4(),), (uuid4(),)]

    tenants_res = MagicMock()
    tenants_res.all.return_value = [("cbe",), ("missing-one",)]

    schema_cbe_exists = MagicMock()
    schema_cbe_exists.first.return_value = (1,)

    cbe_del_res = MagicMock()
    cbe_del_res.all.return_value = [(uuid4(),)]

    schema_missing = MagicMock()
    schema_missing.first.return_value = None

    mock_db.execute.side_effect = [
        sa_del_res,
        tenants_res,
        schema_cbe_exists,
        MagicMock(),  # set_tenant_search_path('tenant_cbe', is_local=True)
        cbe_del_res,
        schema_missing,
    ]

    @asynccontextmanager
    async def _factory():
        yield mock_db

    with patch("app.workers.token_cleanup.session_factory", new=_factory):
        summary = await cleanup_revoked_refresh_tokens({})

    assert summary == {
        "super_admin_deleted": 2,
        "tenant_deleted": 1,
        "tenants_processed": 1,
    }
    mock_db.commit.assert_awaited_once()
    executed_sql = "\n".join(str(c.args[0]) for c in mock_db.execute.call_args_list)
    assert "DELETE FROM public.platform_admin_refresh_tokens" in executed_sql
    assert "set_config" in executed_sql
    assert "DELETE FROM refresh_tokens" in executed_sql


def test_worker_settings_registers_24h_token_cleanup_cron() -> None:
    assert cleanup_revoked_refresh_tokens in WorkerSettings.functions
    assert len(WorkerSettings.cron_jobs) == 1
    assert WorkerSettings.cron_jobs[0].coroutine is cleanup_revoked_refresh_tokens
