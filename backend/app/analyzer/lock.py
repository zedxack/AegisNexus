"""Single-instance guard: a session-level PostgreSQL advisory lock held on a dedicated connection
for the whole life of the analyzer process (released automatically if the process dies)."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

ANALYZER_LOCK_KEY = 0x41656769734E78  # "AegisNx"
RESPONDER_LOCK_KEY = 0x41656769734E79  # one per process kind (ADR 0006)


async def acquire_singleton_lock(
    engine: AsyncEngine, key: int = ANALYZER_LOCK_KEY
) -> AsyncConnection | None:
    """The connection holding the lock (keep it open!), or None if another instance has it."""
    conn = await engine.connect()
    got = await conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})
    if not got:
        await conn.close()
        return None
    await conn.commit()  # end the implicit transaction; the session-level lock stays
    return conn


async def lock_still_held(conn: AsyncConnection) -> bool:
    """False if the connection died (the lock died with it)."""
    try:
        await conn.scalar(text("SELECT 1"))
        await conn.commit()
        return True
    except Exception:
        return False
