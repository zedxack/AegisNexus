"""The analyzer/responder healthcheck: healthy only while the singleton advisory lock is held."""

from sqlalchemy.ext.asyncio import AsyncEngine

from app import lockprobe
from app.analyzer.lock import acquire_singleton_lock

KEY = 0x41656769734E7F  # a key no real process uses


async def test_the_probe_sees_the_lock_only_while_it_is_held(engine: AsyncEngine) -> None:
    assert not await lockprobe.held(KEY, engine)
    conn = await acquire_singleton_lock(engine, KEY)
    assert conn is not None
    try:
        assert await lockprobe.held(KEY, engine)
    finally:
        await conn.close()
    assert not await lockprobe.held(KEY, engine)  # a dead process / connection = unhealthy


def test_the_probe_refuses_unknown_names() -> None:
    assert lockprobe.main(["nope"]) == 2
    assert lockprobe.main([]) == 2
