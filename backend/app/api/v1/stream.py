"""Server-Sent Events: new / changed alerts, incidents and actions (ADR 0010 s.8).

The producers (analyzer, responder) are other processes, so the stream polls the database every
`sse_poll_seconds` for rows whose change time is newer than a cursor. Events carry only ids and
status; the client refetches details through the normal read API.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.deps import Engine, Viewer, utcnow
from app.auth.sessions import lookup_session
from app.core.config import get_settings

router = APIRouter(tags=["stream"])

# kind -> SQL returning (id, change time `at`, status, hostname, extra, phase). `at` is updated_at,
# which a DB trigger (migration 0009) moves on EVERY update, whichever process wrote it.
_QUERIES: dict[str, str] = {
    "alert": (
        "SELECT a.id, a.updated_at AS at, a.state AS status, s.hostname, a.severity AS extra, "
        "NULL AS phase FROM alerts a JOIN servers s ON s.id = a.server_id "
        "WHERE a.updated_at > :since ORDER BY at LIMIT 200"
    ),
    "incident": (
        "SELECT i.id, i.updated_at AS at, i.status, s.hostname, i.severity AS extra, "
        "NULL AS phase FROM incidents i JOIN servers s ON s.id = i.server_id "
        "WHERE i.updated_at > :since ORDER BY at LIMIT 200"
    ),
    "action": (
        "SELECT x.id, x.updated_at AS at, x.status, s.hostname, x.risk_level AS extra, "
        "x.phase FROM actions x JOIN servers s ON s.id = x.server_id "
        "WHERE x.updated_at > :since ORDER BY at LIMIT 200"
    ),
}


def sse_message(event_id: str, kind: str, data: dict[str, Any]) -> str:
    return f"id: {event_id}\nevent: {kind}\ndata: {json.dumps(data, default=str)}\n\n"


async def poll_changes(
    engine: AsyncEngine, since: datetime
) -> list[tuple[datetime, str, dict[str, Any]]]:
    out: list[tuple[datetime, str, dict[str, Any]]] = []
    async with engine.connect() as conn:
        for kind, sql in _QUERIES.items():
            for r in (await conn.execute(text(sql), {"since": since})).all():
                out.append((r.at, kind, {"id": str(r.id), "status": r.status,
                                          "hostname": r.hostname, "extra": r.extra,
                                          "phase": r.phase}))  # fmt: skip
    out.sort(key=lambda e: e[0])
    return out


OVERLAP_SECONDS = 10  # how far behind the cursor each poll re-reads (late commits)
_EVENT_ID = re.compile(r"[0-9]{1,18}")


def parse_last_event_id(value: str | None) -> datetime | None:
    """The cursor a client resumes from; anything malformed means "start from now"."""
    if value is None or not _EVENT_ID.fullmatch(value):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1_000_000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


async def event_stream(
    engine: AsyncEngine,
    since: datetime,
    poll_seconds: float,
    heartbeat_seconds: float,
    still_allowed: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Yields SSE frames forever. `since` is the cursor (events strictly after it). Event ids are
    the change timestamp in microseconds, so `Last-Event-ID` resumes exactly."""
    cursor = since
    seen: dict[tuple[str, str, str], datetime] = {}  # (kind, id, status@time) -> change time
    first_poll = True
    last_beat = asyncio.get_running_loop().time()
    yield "retry: 3000\n\n"
    while True:
        # Re-read a small overlap: a row committed late may carry a timestamp slightly in the past.
        if still_allowed is not None and not await still_allowed():
            return  # the session ended / the user was disabled: stop sending data
        changes = await poll_changes(engine, cursor - timedelta(seconds=OVERLAP_SECONDS))
        for at, kind, data in changes:
            key = (kind, data["id"], f"{data['status']}@{at.isoformat()}")
            if key in seen:
                continue
            seen[key] = at
            if first_poll and at <= since:
                continue  # the overlap only re-reads what the client already has (resume)
            cursor = max(cursor, at)
            yield sse_message(str(int(at.timestamp() * 1_000_000)), kind, data)
            last_beat = asyncio.get_running_loop().time()
        first_poll = False
        # Forget only what can no longer be re-read (older than the overlap): clearing everything
        # would re-send the whole overlap window as duplicates.
        horizon = cursor - timedelta(seconds=OVERLAP_SECONDS + 1)
        for k in [k for k, t in seen.items() if t < horizon]:
            del seen[k]
        if asyncio.get_running_loop().time() - last_beat >= heartbeat_seconds:
            yield ": ping\n\n"
            last_beat = asyncio.get_running_loop().time()
        await asyncio.sleep(poll_seconds)


@router.get("/stream")
async def stream(
    request: Request,
    _: Viewer,
    engine: Engine,
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    settings = get_settings()
    since = parse_last_event_id(last_event_id) or utcnow()
    token = request.cookies.get(settings.session_cookie_name, "")

    async def still_allowed() -> bool:
        """Re-checked every poll: `users disable`, logout and expiry end an open stream."""
        async with engine.connect() as conn:
            return await lookup_session(conn, token, utcnow()) is not None

    return StreamingResponse(
        event_stream(
            engine, since, settings.sse_poll_seconds, settings.sse_heartbeat_seconds, still_allowed
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
