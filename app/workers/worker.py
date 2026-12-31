import os
from collections.abc import Callable
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings

from app.workers.email_worker import send_invitation_email
from app.workers.ingestion_worker import (
    extract_ingestion_batch,
    index_article,
    index_ingestion_batch,
)
from app.workers.token_cleanup import cleanup_revoked_refresh_tokens


async def ping(ctx: dict[str, Any]) -> str:
    return "pong"


# Arq WorkerSettings:
# Arq reads this class when running `arq app.workers.worker.WorkerSettings`.
# - `functions`: Tasks that can be enqueued on demand via `arq_pool.enqueue_job(...)`.
# - `cron_jobs`: Tasks that Arq automatically runs on a schedule (no external crontab needed).
class WorkerSettings:
    functions: ClassVar[list[Callable[..., Any]]] = [
        ping,
        extract_ingestion_batch,
        index_ingestion_batch,
        index_article,
        cleanup_revoked_refresh_tokens,
        send_invitation_email,
    ]
    # Run `cleanup_revoked_refresh_tokens` once every 24 hours at 00:00 UTC.
    cron_jobs: ClassVar[list[Any]] = [
        cron(cleanup_revoked_refresh_tokens, hour=0, minute=0),
    ]
    redis_settings = RedisSettings.from_dsn(
        os.getenv("REDIS_URL", "redis://redis:6379/0")
    )
