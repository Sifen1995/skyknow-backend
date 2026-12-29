import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_VALID_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def validate_schema_name(schema_name: str) -> str:
    """Ensure a PostgreSQL schema identifier is strictly safe."""
    if not _VALID_SCHEMA_RE.fullmatch(schema_name):
        raise ValueError(f"Invalid tenant schema identifier: {schema_name!r}")
    return schema_name


async def set_tenant_search_path(
    session: AsyncSession, schema_name: str, *, is_local: bool = False
) -> None:
    """Set PostgreSQL search_path safely using parameterized set_config()."""
    safe_schema = validate_schema_name(schema_name)
    await session.execute(
        select(func.set_config("search_path", f"{safe_schema}, public", is_local))
    )


def build_session_factory(database_url: str) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        create_async_engine(database_url, pool_pre_ping=True),
        expire_on_commit=False,
    )
