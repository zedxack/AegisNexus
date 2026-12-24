import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from datetime import date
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
# the default under test, whatever the developer's .env says (tests that need it on switch it on)
os.environ["ASSISTANT_ENABLED"] = "false"
os.environ["ASSISTANT_VOICE_ENABLED"] = "false"
get_settings.cache_clear()
assert get_settings().postgres_db == TEST_DB

import app.db.session as _app_session  # noqa: E402
from app.db.session import dispose_engine  # noqa: E402

# Stage 12b (G10), `make test-roles`: the application's OWN engine (app.db.session, used by the API
# and everything behind it) runs as this role via SET ROLE, while fixtures keep the owner. A missing
# grant then fails the API tests exactly as it would fail in the deployed backend.
APP_ROLE = os.environ.get("AEGIS_TEST_APP_ROLE", "")
if APP_ROLE:
    from sqlalchemy import event as _event

    _create = _app_session.create_async_engine

    def _role_engine(*a: object, **kw: object) -> AsyncEngine:
        eng = _create(*a, **kw)  # type: ignore[arg-type]

        @_event.listens_for(eng.sync_engine, "connect")
        def _set_role(dbapi_conn: object, _: object) -> None:
            cur = dbapi_conn.cursor()  # type: ignore[attr-defined]
            cur.execute(f'SET ROLE "{APP_ROLE}"')
            cur.close()
            dbapi_conn.commit()  # type: ignore[attr-defined]  # else rollback undoes it

        return eng

    _app_session.create_async_engine = _role_engine  # type: ignore[assignment]
from app.main import app  # noqa: E402
from app.services.partitions import ensure_partitions  # noqa: E402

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


async def ensure_test_partitions() -> None:
    """The migration creates partitions from TODAY on, the maintenance loop also keeps yesterday
    (days_back=1). Tests write samples up to a few minutes into the past, which fell into the
    missing yesterday partition during the first minutes after 00:00 UTC (flaky CheckViolation).
    Some assistant tests write samples at a fixed date (2026-12-05): their days are created too."""
    eng = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        async with eng.begin() as conn:
            await ensure_partitions(conn, days_ahead=3, days_back=1)
            # the assistant fixtures write at a FIXED date (assistant_helpers.NOW = 2026-12-05):
            # create exactly those days, whatever today is (reviewer, after test v2)
            await ensure_partitions(conn, today=date(2026, 11, 28), days_ahead=10)
    finally:
        await eng.dispose()


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    """Fresh schema for the whole run: create DB, downgrade base (clears stale state), upgrade
    head; downgrade base afterwards."""
    asyncio.run(_ensure_test_database())
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    asyncio.run(ensure_test_partitions())
    yield
    command.downgrade(cfg, "base")


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    """Engine on the test DB; business tables are emptied first (audit_logs is append-only
    and cannot be truncated, so tests must not depend on its row count)."""
    eng = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async with eng.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE servers, users, playbooks, notifications, experiment_runs, "
                "runtime_settings CASCADE"
            )
        )
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await dispose_engine()


@pytest_asyncio.fixture
async def api(engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    """Client for the dashboard API. Each test gets its own peer IP: the login rate limit counts
    failures per IP in audit_logs (append-only, never truncated), so tests must not share one."""
    import random

    ip = f"10.{random.randint(1, 254)}.{random.randint(1, 254)}.{random.randint(1, 254)}"
    transport = httpx.ASGITransport(app=app, client=(ip, 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await dispose_engine()
