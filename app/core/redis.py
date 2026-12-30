from typing import cast

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from redis.asyncio import Redis

_redis_client: Redis | None = None
_arq_pool: ArqRedis | None = None


def create_redis_client(url: str) -> Redis:
    """Create a standalone Redis async client."""
    return cast(
        Redis,
        Redis.from_url(url, decode_responses=True),
    )


def init_redis(url: str) -> Redis:
    """Initialize the global Redis client."""
    global _redis_client
    _redis_client = create_redis_client(url)
    return _redis_client


def get_redis() -> Redis:
    """Get the initialized global Redis client."""
    if _redis_client is None:
        raise RuntimeError(
            "Redis client is not initialized. Ensure init_redis() was called."
        )
    return _redis_client


async def close_redis() -> None:
    """Close the global Redis client connection pool."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


async def init_arq_pool(url: str) -> ArqRedis:
    """Initialize the global Arq Redis connection pool."""
    global _arq_pool
    _arq_pool = await create_pool(RedisSettings.from_dsn(url))
    return _arq_pool


async def get_or_init_arq_pool(url: str) -> ArqRedis:
    """Return the global Arq Redis pool, initializing it lazily if needed."""
    if _arq_pool is None:
        return await init_arq_pool(url)
    return _arq_pool


def get_arq_pool() -> ArqRedis:
    """Get the initialized global Arq Redis connection pool."""
    if _arq_pool is None:
        raise RuntimeError(
            "Arq Redis pool is not initialized. Ensure init_arq_pool() was called."
        )
    return _arq_pool


async def close_arq_pool() -> None:
    """Close the global Arq Redis connection pool."""
    global _arq_pool
    if _arq_pool is not None:
        await _arq_pool.aclose()
        _arq_pool = None
