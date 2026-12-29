from arq.connections import ArqRedis
from redis.asyncio import Redis

from app.config import settings
from app.core.redis import get_or_init_arq_pool
from app.core.redis import get_redis as core_get_redis


def get_redis() -> Redis:
    """FastAPI dependency injection provider for the initialized Redis client."""
    return core_get_redis()


async def get_arq_redis() -> ArqRedis:
    """FastAPI dependency injection provider for the Arq Redis pool."""
    return await get_or_init_arq_pool(settings.REDIS_URL)
