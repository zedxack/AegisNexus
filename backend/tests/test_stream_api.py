"""Stage 10a: Server-Sent Events. The generator against the real DB, then a real HTTP stream
(uvicorn on a free port; ASGITransport buffers whole responses and cannot test streaming)."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.v1.stream import event_stream
from app.db.session import dispose_engine
from app.main import app
from tests.api_helpers import PASSWORD, make_user
from tests.responder_helpers import add_alert, add_server, install_playbook, settings_for, utcnow
from tests.test_control_api import pending
from tests.test_responder import L3


async def next_frame(gen: AsyncIterator[str], limit: float = 5) -> str:
    return await asyncio.wait_for(anext(gen), limit)


async def frames_until(
    gen: AsyncIterator[str], kinds: set[str], limit: float = 8
) -> list[dict[str, Any]]:
    """Collect `event:` frames until every kind in `kinds` was seen."""
    got: list[dict[str, Any]] = []
    seen: set[str] = set()
    async with asyncio.timeout(limit):
        while not kinds <= seen:
            frame = await anext(gen)
            if "event:" not in frame:
                continue
            lines = dict(ln.split(": ", 1) for ln in frame.strip().splitlines())
            got.append(
                {"id": lines["id"], "kind": lines["event"], "data": json.loads(lines["data"])}
            )
            seen.add(lines["event"])
    return got


async def test_stream_emits_alert_incident_and_action_events(engine: AsyncEngine) -> None:
    since = utcnow() - timedelta(seconds=1)
    gen = event_stream(engine, since, poll_seconds=0.1, heartbeat_seconds=60)
    assert await next_frame(gen) == "retry: 3000\n\n"
    await install_playbook(engine, **L3)
    await pending(engine, "web-01", settings_for())  # alert + incident + action, via the responder
    events = await frames_until(gen, {"alert", "incident", "action"})
    by = {e["kind"]: e["data"] for e in events}
    assert by["alert"]["hostname"] == "web-01" and by["alert"]["status"] == "firing"
    assert by["incident"]["status"] == "open"
    assert by["action"]["status"] == "pending_approval" and by["action"]["extra"] == "L3"
    await gen.aclose()


async def test_stream_reports_status_changes_and_never_repeats_an_event(
    engine: AsyncEngine,
) -> None:
    gen = event_stream(
        engine, utcnow() - timedelta(seconds=1), poll_seconds=0.1, heartbeat_seconds=60
    )
    await next_frame(gen)
    async with engine.begin() as conn:
        sid = await add_server(conn, "db-01")
        aid, _ = await add_alert(conn, sid, "mem_high", "", "warning", now=utcnow())
    first = [e for e in await frames_until(gen, {"alert"}) if e["kind"] == "alert"]
    assert first[0]["data"]["status"] == "firing"
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE alerts SET state = 'resolved', resolved_at = now() WHERE id = :a"),
            {"a": aid},
        )
    second = [e for e in await frames_until(gen, {"alert"}) if e["kind"] == "alert"]
    assert second[0]["data"]["status"] == "resolved" and second[0]["id"] != first[0]["id"]
    with pytest.raises(TimeoutError):  # nothing new: no duplicate of either event, only silence
        async with asyncio.timeout(0.6):
            while "event:" not in await anext(gen):
                pass
    await gen.aclose()


async def test_stream_sends_heartbeats_when_idle(engine: AsyncEngine) -> None:
    gen = event_stream(engine, utcnow(), poll_seconds=0.05, heartbeat_seconds=0.2)
    await next_frame(gen)
    assert await next_frame(gen) == ": ping\n\n"
    await gen.aclose()


async def test_stream_resumes_from_last_event_id(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        sid = await add_server(conn, "web-01")
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow() - timedelta(seconds=30))
    g1 = event_stream(
        engine, utcnow() - timedelta(minutes=5), poll_seconds=0.1, heartbeat_seconds=60
    )
    await next_frame(g1)
    first = (await frames_until(g1, {"alert"}))[0]
    await g1.aclose()
    # reconnect with Last-Event-ID = what the first event carried: that event is not replayed
    from datetime import UTC, datetime

    resume = datetime.fromtimestamp(int(first["id"]) / 1_000_000, tz=UTC)
    g2 = event_stream(engine, resume, poll_seconds=0.1, heartbeat_seconds=60)
    await next_frame(g2)
    async with engine.begin() as conn:
        await add_alert(conn, sid, "mem_high", "", "warning", now=utcnow())
    nxt = (await frames_until(g2, {"alert"}))[0]
    assert int(nxt["id"]) > int(first["id"])
    await g2.aclose()


@asynccontextmanager
async def live_server() -> AsyncIterator[str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task
        await dispose_engine()


async def test_stream_over_real_http_needs_a_session_and_delivers_events(
    engine: AsyncEngine,
) -> None:
    _, username = await make_user(engine, "viewer")
    async with live_server() as base, httpx.AsyncClient(base_url=base, timeout=10) as c:
        assert (await c.get("/api/v1/stream")).status_code == 401
        assert (
            await c.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
        ).status_code == 200
        async with c.stream("GET", "/api/v1/stream") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.headers["cache-control"] == "no-cache"
            lines = r.aiter_lines()
            async with engine.begin() as conn:
                sid = await add_server(conn, "web-01")
                await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
            async with asyncio.timeout(8):
                async for line in lines:
                    if line.startswith("event: "):
                        assert line in ("event: alert", "event: incident")
                        break


# ------------------------------------------------- completeness: every writer reaches the client


async def test_analyzer_severity_escalation_reaches_an_sse_client(engine: AsyncEngine) -> None:
    """The REAL analyzer cycle (raw SQL) escalates warning -> critical; the SSE client sees it."""
    from app.analyzer.engine import run_cycle
    from app.core.config import Settings
    from tests.helpers import make_server, put_samples
    from tests.test_analyzer import RULES, T0, at, cpu

    settings = Settings(  # type: ignore[call-arg]
        telegram_bot_token=None, telegram_chat_id="123", incident_resolve_after_seconds=300
    )
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)  # warning
    await run_cycle(engine, RULES, settings, T0)  # opens the incident (severity warning)
    gen = event_stream(engine, T0 + timedelta(seconds=1), poll_seconds=0.1, heartbeat_seconds=60)
    await next_frame(gen)
    async with engine.begin() as c:
        await put_samples(c, sid, "service.up", [(0, 0), (15, 0), (30, 0)], T0, label="nginx")
        await put_samples(c, sid, "cpu.percent", [(15, 99), (30, 99)], T0)
    res = await run_cycle(engine, RULES, settings, at(30))
    assert res.incidents_escalated == 1
    events = [e for e in await frames_until(gen, {"incident"}) if e["kind"] == "incident"]
    assert events[0]["data"]["extra"] == "critical" and events[0]["data"]["status"] == "open"
    assert events[0]["data"]["hostname"] == "web-1"
    await gen.aclose()


async def test_phase_changes_without_a_status_change_are_streamed(engine: AsyncEngine) -> None:
    """dry_run -> approval keeps status = pending_approval; this is the moment a human can act."""
    from app.responder.engine import tick
    from tests.responder_helpers import agent_finishes, one_action
    from tests.test_responder import DRY

    await install_playbook(engine, **L3)
    s = settings_for()
    async with engine.begin() as conn:
        sid = await add_server(conn, "web-01")
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    await tick(engine, s, utcnow())
    a = await one_action(engine)
    assert a.phase == "dry_run"
    gen = event_stream(engine, utcnow(), poll_seconds=0.1, heartbeat_seconds=60)
    await next_frame(gen)
    await agent_finishes(engine, a.id, output=DRY)
    await tick(engine, s, utcnow())  # -> phase approval
    seen: list[dict[str, Any]] = []
    while not any(e["data"].get("phase") == "approval" for e in seen):
        seen += [e for e in await frames_until(gen, {"action"}) if e["kind"] == "action"]
    last = next(e for e in seen if e["data"]["phase"] == "approval")
    assert last["data"]["status"] == "pending_approval" and last["data"]["id"] == str(a.id)
    await gen.aclose()


async def test_trigger_moves_updated_at_for_any_writer_and_respects_an_explicit_value(
    engine: AsyncEngine,
) -> None:
    from tests.responder_helpers import one_action

    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", settings_for())
    explicit = utcnow() + timedelta(days=1)
    async with engine.begin() as conn:

        async def stamp(table: str, where: str, **p: Any) -> Any:
            return await conn.scalar(text(f"SELECT updated_at FROM {table} WHERE {where}"), p)

        before = {
            "actions": await stamp("actions", "id = :i", i=aid),
            "alerts": await stamp("alerts", "true"),
            "incidents": await stamp("incidents", "true"),
        }
    await asyncio.sleep(0.05)
    async with engine.begin() as conn:  # writes that touch neither status nor any timestamp
        await conn.execute(text("UPDATE actions SET output = 'x' WHERE id = :i"), {"i": aid})
        await conn.execute(text("UPDATE alerts SET message = message || '!'"))
        await conn.execute(text("UPDATE incidents SET root_cause = 'c'"))
    async with engine.connect() as conn:
        after = {
            "actions": await conn.scalar(
                text("SELECT updated_at FROM actions WHERE id = :i"), {"i": aid}
            ),
            "alerts": await conn.scalar(text("SELECT updated_at FROM alerts")),
            "incidents": await conn.scalar(text("SELECT updated_at FROM incidents")),
        }
    assert all(after[k] > before[k] for k in before), (before, after)
    async with engine.begin() as conn:  # a writer that sets it itself (the analyzer) wins
        await conn.execute(
            text("UPDATE incidents SET updated_at = :t, root_cause = 'd'"), {"t": explicit}
        )
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT updated_at FROM incidents")) == explicit
    assert (await one_action(engine, id=aid)).updated_at == after["actions"]


# ------------------------------------------------------------------- review findings (stage 10a)


def test_last_event_id_parsing_never_raises() -> None:
    from app.api.v1.stream import parse_last_event_id

    assert parse_last_event_id(None) is None and parse_last_event_id("") is None
    for bad in ("abc", "²", "-5", "1.5", "9" * 30, "١٢٣"):  # incl. non-ASCII digits, overflow
        assert parse_last_event_id(bad) is None, bad
    assert parse_last_event_id("1796357425637837").year == 2026  # type: ignore[union-attr]


async def test_stream_stops_when_the_session_is_no_longer_allowed(engine: AsyncEngine) -> None:
    allowed = True

    async def still_allowed() -> bool:
        return allowed

    gen = event_stream(engine, utcnow(), 0.05, 60, still_allowed)
    await next_frame(gen)
    allowed = False
    with pytest.raises(StopAsyncIteration):
        await next_frame(gen)


async def test_open_stream_ends_when_the_user_is_disabled_and_bad_last_event_id_is_not_a_500(
    engine: AsyncEngine,
) -> None:
    uid, username = await make_user(engine, "viewer")
    async with live_server() as base, httpx.AsyncClient(base_url=base, timeout=10) as c:
        await c.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
        async with c.stream(
            "GET", "/api/v1/stream", headers={"Last-Event-ID": "²".encode("latin-1")}
        ) as r:
            assert r.status_code == 200  # was a 500 (int("²"))
        async with c.stream("GET", "/api/v1/stream", headers={"Last-Event-ID": "9" * 30}) as r:
            assert r.status_code == 200
        async with c.stream("GET", "/api/v1/stream") as r:
            lines = r.aiter_lines()
            assert await anext(lines) == "retry: 3000"
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE users SET is_active = false WHERE id = :i"), {"i": uid}
                )
            async with asyncio.timeout(8):
                async for _ in lines:  # the server closes the stream: the loop ends by itself
                    pass


async def test_a_row_committed_late_with_an_old_timestamp_is_still_delivered(
    engine: AsyncEngine,
) -> None:
    gen = event_stream(
        engine, utcnow() - timedelta(seconds=1), poll_seconds=0.1, heartbeat_seconds=60
    )
    await next_frame(gen)
    async with engine.begin() as conn:
        sid = await add_server(conn, "web-01")
        await add_alert(conn, sid, "cpu_high", "", "warning", now=utcnow())
    await frames_until(gen, {"alert"})  # the cursor is now at "now"
    async with engine.begin() as conn:  # a slow cycle commits a row stamped 6 s ago
        aid, _ = await add_alert(conn, sid, "mem_high", "", "warning", now=utcnow())
        await conn.execute(
            text("UPDATE alerts SET updated_at = now() - interval '6 seconds' WHERE id = :a"),
            {"a": aid},
        )
    late = [e for e in await frames_until(gen, {"alert"}) if e["kind"] == "alert"]
    assert late[-1]["data"]["id"] == str(aid)
    await gen.aclose()
