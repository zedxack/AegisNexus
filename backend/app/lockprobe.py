"""Container healthcheck for the analyzer and the responder (`python -m app.lockprobe NAME`).

Both processes hold a session-level advisory lock on a dedicated connection for their whole life
(app.analyzer.lock). The probe exits 0 only if that lock is held by some session right now: the
process is alive, its database connection is alive, and it has not given up its singleton role.
It reads `pg_locks` only and prints nothing from the database.
"""

import asyncio
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.lock import ANALYZER_LOCK_KEY, RESPONDER_LOCK_KEY
from app.db.session import dispose_engine, get_engine

KEYS = {"analyzer": ANALYZER_LOCK_KEY, "responder": RESPONDER_LOCK_KEY}


async def held(key: int, engine: AsyncEngine | None = None) -> bool:
    """True if a session holds the advisory lock `key` (a bigint is stored as classid:objid)."""
    own = engine is None
    engine = engine or get_engine()
    try:
        async with engine.connect() as conn:
            n = await conn.scalar(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted "
                    "AND objsubid = 1 AND classid = :hi AND objid = :lo"
                ),
                {"hi": key >> 32, "lo": key & 0xFFFFFFFF},
            )
        return bool(n)
    finally:
        if own:
            await dispose_engine()


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in KEYS:
        print("usage: python -m app.lockprobe analyzer|responder", file=sys.stderr)
        return 2
    return 0 if asyncio.run(held(KEYS[argv[0]])) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
