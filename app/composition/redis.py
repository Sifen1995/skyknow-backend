from redis.asyncio import Redis

from app.core.redis import get_redis as core_get_redis


def get_redis() -> Redis:
    """FastAPI dependency injection provider for the initialized Redis client."""
    return core_get_redis()
