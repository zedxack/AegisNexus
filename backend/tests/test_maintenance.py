import asyncio
import contextlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings, get_settings
from app.main import app
from app.services.maintenance import mark_stale_servers_offline, run_maintenance
from app.services.partitions import partition_name, utc_today
from tests.helpers import enroll


def fast_settings(**over: object) -> Settings:
    return get_settings().model_copy(
        update={
            "partition_check_interval_seconds": 0.2,
            "prune_interval_seconds": 0.2,
            "offline_check_interval_seconds": 0.2,
            "offline_after_seconds": 1,
            **over,
        }
    )


async def wait_for(check: Callable, limit: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit
    while asyncio.get_running_loop().time() < deadline:
        if await check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met in time")


async def partition_exists(engine: AsyncEngine, name: str) -> bool:
    async with engine.connect() as conn:
        return bool(await conn.scalar(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": name}))


async def test_offline_detection_writes_audit_row_once(engine: AsyncEngine) -> None:
    now = datetime.now(UTC)
    async with engine.begin() as conn:
        await enroll(conn, "stale-01", status="online", last_seen_at=now - timedelta(seconds=300))
        await enroll(conn, "fresh-01", status="online", last_seen_at=now - timedelta(seconds=5))
        await enroll(
            conn,
            "dead-01",
            status="online",
            last_seen_at=now - timedelta(seconds=300),
            is_active=False,
        )
    assert await mark_stale_servers_offline(engine, 60) == ["stale-01"]
    assert await mark_stale_servers_offline(engine, 60) == []  # no repeated transition

    async with engine.connect() as conn:
        statuses = dict((await conn.execute(text("SELECT hostname, status FROM servers"))).all())
        audits = (
            await conn.execute(
                text(
                    "SELECT actor_type, details->>'hostname' AS h FROM audit_logs "
                    "WHERE action = 'server.offline'"
                )
            )
        ).all()
    assert statuses == {"stale-01": "offline", "fresh-01": "online", "dead-01": "online"}
    assert [(a.actor_type, a.h) for a in audits if a.h == "stale-01"] == [("system", "stale-01")]
    assert not [a for a in audits if a.h in ("fresh-01", "dead-01")]


async def test_loop_recreates_partitions_and_marks_offline(engine: AsyncEngine) -> None:
    today = utc_today()
    missing = [partition_name(today - timedelta(days=1)), partition_name(today + timedelta(days=3))]
    async with engine.begin() as conn:
        for name in missing:  # both empty here, safe to drop
            await conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
        await enroll(
            conn,
            "loop-01",
            status="online",
            last_seen_at=datetime.now(UTC) - timedelta(seconds=600),
        )
    task = asyncio.create_task(run_maintenance(engine, fast_settings()))
    try:

        async def done() -> bool:
            async with engine.connect() as conn:
                st = await conn.scalar(text("SELECT status FROM servers WHERE hostname='loop-01'"))
            return (
                st == "offline"
                and await partition_exists(engine, missing[0])
                and await partition_exists(engine, missing[1])
            )

        await wait_for(done)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_loop_survives_errors() -> None:
    dead = create_async_engine(
        get_settings().database_url.replace(f":{get_settings().postgres_port}/", ":1/"),
        poolclass=NullPool,
    )
    task = asyncio.create_task(run_maintenance(dead, fast_settings()))
    try:
        await asyncio.sleep(1.0)  # several failing rounds
        assert not task.done(), "maintenance loop died on errors"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await dead.dispose()


async def test_lifespan_starts_maintenance_on_startup(engine: AsyncEngine, monkeypatch) -> None:
    from app.db.session import dispose_engine

    name = partition_name(utc_today() + timedelta(days=2))
    async with engine.begin() as conn:
        await conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
    monkeypatch.setenv("MAINTENANCE_ENABLED", "true")
    get_settings.cache_clear()
    try:
        async with app.router.lifespan_context(app):
            await wait_for(lambda: partition_exists(engine, name))
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        await dispose_engine()


async def test_offline_job_waits_for_startup_grace(engine: AsyncEngine) -> None:
    """Right after process start a long-silent server must NOT be marked offline; only once
    offline_after + one check interval have passed."""
    async with engine.begin() as conn:
        await enroll(
            conn,
            "grace-01",
            status="online",
            last_seen_at=datetime.now(UTC) - timedelta(seconds=600),
        )
    settings = fast_settings(offline_after_seconds=2.0, offline_check_interval_seconds=0.5)
    grace_ends = 2.0 + 0.5  # offline_after + one check interval, in virtual seconds

    async def status() -> str | None:
        async with engine.connect() as conn:
            return await conn.scalar(text("SELECT status FROM servers WHERE hostname='grace-01'"))

    class VirtualTime:
        """Virtual clock: sleep() advances it instantly, so no real waiting and no timing
        margin that a slow CI machine could break."""

        def __init__(self) -> None:
            self.now = 0.0
            self.observed: list[tuple[float, str | None]] = []

        def clock(self) -> float:
            return self.now

        async def sleep(self, seconds: float) -> None:
            current = await status()
            self.observed.append((self.now, current))
            if current == "offline" or self.now > 60:
                raise asyncio.CancelledError  # ends run_maintenance
            self.now += seconds

    vt = VirtualTime()
    with contextlib.suppress(asyncio.CancelledError):
        await run_maintenance(engine, settings, clock=vt.clock, sleep=vt.sleep)

    before = [st for t, st in vt.observed if t < grace_ends]
    assert before and all(st == "online" for st in before), vt.observed
    first_offline = next(t for t, st in vt.observed if st == "offline")
    assert first_offline >= grace_ends, vt.observed


async def _is(fn: Callable, expected: str) -> bool:
    return await fn() == expected
