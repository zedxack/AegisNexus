import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import httpx
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.core.config import get_settings

# Tests never touch the dev database: redirect settings to a separate DB *before* the app
# (and Alembic's env.py, which reads the same settings) is used.
TEST_DB = "aegisnexus_test"
os.environ["POSTGRES_DB"] = TEST_DB
os.environ["MAINTENANCE_ENABLED"] = "false"  # tests start the loop explicitly
get_settings.cache_clear()
assert get_settings().postgres_db == TEST_DB

from app.db.session import dispose_engine  # noqa: E402
from app.main import app  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return cfg


async def _ensure_test_database() -> None:
    """Create the test DB if missing, via an admin connection to the `postgres` DB."""
    s = get_settings()
    conn = await asyncpg.connect(
        host=s.postgres_host,
        port=s.postgres_port,
        user=s.postgres_user,
        password=s.postgres_password,
        database="postgres",
    )
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEST_DB)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    """Fresh schema for the whole run: create DB, downgrade base (clears stale state), upgrade
    head; downgrade base afterwards."""
    asyncio.run(_ensure_test_database())
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield
    command.downgrade(cfg, "base")


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    """Engine on the test DB; business tables are emptied first (audit_logs is append-only
    and cannot be truncated, so tests must not depend on its row count)."""
    eng = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async with eng.begin() as conn:
        await conn.execute(
            text("TRUNCATE servers, users, playbooks, notifications, experiment_runs CASCADE")
        )
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await dispose_engine()
