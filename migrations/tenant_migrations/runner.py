import asyncio
import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

# Ensure project root is in sys.path when running script directly
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings

VERSIONS_DIR = Path(__file__).parent / "versions"

ENSURE_HISTORY_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS migration_history (
    version VARCHAR(100) PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def generate_schema_name(subdomain: str) -> str:
    clean = re.sub(r"[^a-z0-9]", "_", subdomain.lower()).strip("_")
    return f"tenant_{clean}"


def load_migration_module(file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(file_path.stem, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load migration module from {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def run_tenant_migrations() -> None:
    # Ignore __init__.py or any dunder files
    migration_files = sorted(
        f for f in VERSIONS_DIR.glob("*.py") if not f.name.startswith("__")
    )
    if not migration_files:
        print("No tenant migration files found.")
        return

    database_url = settings.DATABASE_URL
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)

    # Multi-tenant schema switching requires statement caching disabled in asyncpg
    engine = create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={
            "statement_cache_size": 0,
            "prepared_statement_cache_size": 0,
        },
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with session_factory() as session:
            await session.execute(text("SET search_path TO public"))
            result = await session.execute(
                text(
                    "SELECT name, subdomain FROM public.tenants WHERE status != 'deleted'"
                )
            )
            tenants = result.fetchall()

            if not tenants:
                print("No active tenants found.")
                return

            for name, subdomain in tenants:
                schema_name = generate_schema_name(subdomain)
                print(f"\n--- Checking tenant: {name} ({schema_name}) ---")
                try:
                    await session.execute(
                        text(f'SET search_path TO "{schema_name}", public')
                    )
                    await session.execute(text(ENSURE_HISTORY_TABLE_SQL))

                    res = await session.execute(
                        text("SELECT version FROM migration_history")
                    )
                    applied_versions = {row[0] for row in res.fetchall()}

                    for file_path in migration_files:
                        version = file_path.stem
                        if version in applied_versions:
                            print(f"Skipping {version} (already applied)")
                            continue

                        print(f"Applying {version} to {schema_name}...")
                        module = load_migration_module(file_path)
                        if hasattr(module, "upgrade"):
                            await module.upgrade(session)
                        else:
                            raise AttributeError(
                                f"Migration module '{version}' does not define an async upgrade(session) function"
                            )

                        await session.execute(
                            text(
                                "INSERT INTO migration_history (version) VALUES (:version) ON CONFLICT (version) DO NOTHING"
                            ),
                            {"version": version},
                        )
                        print(f"Successfully applied {version}")

                    await session.commit()
                    print(f"Done: {name}")

                except Exception as e:
                    await session.rollback()
                    print(f"Failed on {name} ({schema_name}): {e}")
                    raise
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_tenant_migrations())
