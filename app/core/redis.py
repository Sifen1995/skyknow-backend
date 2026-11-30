from typing import cast

from redis.asyncio import Redis

_redis_client: Redis | None = None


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
