"""Assistant API: gates (404 off, 503 during experiments), RBAC, CSRF, rate limits, queue, SSE,
persistence + audit. The model is NOT needed here: the LLM URL points at a closed port, so a
question runs the real path and ends with the real `llm_unavailable` outcome (no fake model).
Answers from the real model: tests/test_assistant_model.py (`make test-assistant`)."""

import contextlib
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant.service import GLOBAL_KEY, LOCK_CLASS
from app.core.config import get_settings
from tests.api_helpers import audit_rows, logged_in
from tests.assistant_helpers import playbooks, seed

BASE = "/api/v1/assistant"
CLOSED_PORT = "http://127.0.0.1:9"


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ASSISTANT_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_LLM_URL", CLOSED_PORT)
    monkeypatch.setenv("ASSISTANT_EMBED_URL", CLOSED_PORT)
    monkeypatch.setenv("ASSISTANT_QUEUE_WAIT_SECONDS", "1")
    get_settings.cache_clear()
    try:
        yield
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def events(body: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for chunk in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in chunk.split("\n"))
        out.append((lines["event"], json.loads(lines["data"])))
    return out


@pytest_asyncio.fixture
async def seeded(engine: AsyncEngine) -> AsyncIterator[None]:
    await seed(engine)
    await playbooks(engine)
    yield


async def test_disabled_means_404_everywhere(api: httpx.AsyncClient, engine: AsyncEngine) -> None:
    assert get_settings().assistant_enabled is False  # the default
    _, h = await logged_in(engine, api, "admin")
    rid = "00000000-0000-7000-8000-000000000000"
    for method, url, body in [
        ("POST", f"{BASE}/ask", {"question": "salom"}),
        ("GET", f"{BASE}/sessions/{rid}", None),
        ("POST", f"{BASE}/feedback", {"message_id": rid, "rating": "up"}),
        ("POST", f"{BASE}/proposals/{rid}/accept", None),
    ]:
        r = await api.request(method, url, json=body, headers=h)
        assert r.status_code == 404, (url, r.text)


async def test_ask_needs_login_and_csrf(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    assert (await api.post(f"{BASE}/ask", json={"question": "salom"})).status_code == 401
    await logged_in(engine, api, "viewer")
    r = await api.post(f"{BASE}/ask", json={"question": "salom"})  # no X-CSRF-Token
    assert r.status_code == 403


async def test_experiment_run_in_progress_is_503(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, h = await logged_in(engine, api, "operator")
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO experiment_runs (name, mode, plan_sha256) VALUES ('t', 'full', 'x')")
        )
    r = await api.post(f"{BASE}/ask", json={"question": "salom"}, headers=h)
    assert r.status_code == 503 and "experiment" in r.json()["detail"]


async def test_ask_streams_persists_and_audits(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None, seeded: None
) -> None:
    user, h = await logged_in(engine, api, "viewer")
    r = await api.post(f"{BASE}/ask", json={"question": "web-01 holati?"}, headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    evs = events(r.text)
    assert [k for k, _ in evs] == ["status", "status", "done"]
    assert evs[0][1]["label"] == "navbatda"
    done = evs[-1][1]
    assert done["status"] == "error" and done["flags"][0]["flag"] == "llm_unavailable"
    assert done["answer"].startswith("Javob bera olmadim")

    s = await api.get(f"{BASE}/sessions/{done['session_id']}")
    assert s.status_code == 200
    msgs = s.json()["messages"]
    assert [(m["role"], m["status"]) for m in msgs] == [("user", "ok"), ("assistant", "error")]
    assert msgs[0]["content"] == "web-01 holati?"
    assert await audit_rows(engine, "assistant.ask", actor_id=user)
    assert await audit_rows(engine, "assistant.answer", actor_id=user)

    # another user does not see it; an admin does
    _, h2 = await logged_in(engine, api, "operator")
    assert (await api.get(f"{BASE}/sessions/{done['session_id']}")).status_code == 404
    await logged_in(engine, api, "admin")
    assert (await api.get(f"{BASE}/sessions/{done['session_id']}")).status_code == 200


async def test_feedback_only_on_own_answers(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "viewer")
    done = events((await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)).text)[-1][1]
    body = {"message_id": done["message_id"], "rating": "down", "correction": "noto'g'ri"}
    r = await api.post(f"{BASE}/feedback", json=body, headers=h)
    assert r.status_code == 200 and r.json()["rating"] == "down"
    r = await api.post(f"{BASE}/feedback", json=body | {"rating": "up"}, headers=h)  # upsert
    assert r.status_code == 200
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT rating FROM assistant_feedback"))).scalars().all()
    assert rows == ["up"]
    assert await audit_rows(engine, "assistant.feedback", actor_id=user)
    _, h2 = await logged_in(engine, api, "operator")
    assert (await api.post(f"{BASE}/feedback", json=body, headers=h2)).status_code == 404


async def test_rate_limit_per_user(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "viewer")
    async with engine.begin() as conn:
        sid = await conn.scalar(
            text(
                "INSERT INTO assistant_sessions (actor, role, channel) "
                "VALUES (:a, 'viewer', 'api') RETURNING id"
            ),
            {"a": f"user:{user}"},
        )
        for k in range(10):  # 10 questions in the last 10 minutes
            await conn.execute(
                text(
                    "INSERT INTO assistant_messages (session_id, role, content) "
                    "VALUES (:s, 'user', :c)"
                ),
                {"s": sid, "c": f"q{k}"},
            )
    r = await api.post(f"{BASE}/ask", json={"question": "yana"}, headers=h)
    assert r.status_code == 429 and "rate limit" in r.json()["detail"]
    _, h2 = await logged_in(engine, api, "viewer")  # someone else is not affected
    assert (await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h2)).status_code == 200


async def test_one_question_at_a_time_per_user(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "viewer")
    async with engine.connect() as holder:  # a question of this user is in progress
        await holder.execute(
            text("SELECT pg_advisory_lock(:c, hashtext(:k))"),
            {"c": LOCK_CLASS, "k": f"user:{user}"},
        )
        await holder.commit()
        r = await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)
        assert r.status_code == 429 and "in progress" in r.json()["detail"]
    r = await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)  # released
    assert r.status_code == 200


async def test_global_queue_of_one(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, h = await logged_in(engine, api, "viewer")
    async with engine.connect() as holder:  # someone else's question is on the model
        await holder.execute(
            text("SELECT pg_advisory_lock(:c, :k)"), {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        )
        await holder.commit()
        r = await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)
    evs = events(r.text)
    assert [k for k, _ in evs] == ["status", "done"]  # waited (1 s here), never started
    assert evs[-1][1]["flags"] == [{"flag": "queue_timeout"}]


async def test_proposal_decisions_need_operator(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None, seeded: None
) -> None:
    async with engine.begin() as conn:
        sid = await conn.scalar(
            text(
                "INSERT INTO assistant_sessions (actor, role, channel) "
                "VALUES ('user:x', 'operator', 'api') RETURNING id"
            )
        )
        srv = await conn.scalar(text("SELECT id FROM servers WHERE hostname = 'web-01'"))
        # the API uses the real clock: a fresh alert (the responder skips stale ones)
        await conn.execute(text("UPDATE alerts SET started_at = now(), first_breach_at = now()"))
        pid = await conn.scalar(
            text(
                "INSERT INTO assistant_proposals (session_id, requested_by, playbook_key, hostname,"
                " "
                "server_id, reason, expires_at) VALUES (:s, 'x', 'kill_cpu_hog', 'web-01', :srv, "
                "'r', now() + interval '30 minutes') RETURNING id"
            ),
            {"s": sid, "srv": srv},
        )
    _, hv = await logged_in(engine, api, "viewer")
    assert (await api.post(f"{BASE}/proposals/{pid}/accept", headers=hv)).status_code == 403
    op, ho = await logged_in(engine, api, "operator")
    assert (await api.post(f"{BASE}/proposals/{pid}/accept")).status_code == 403  # no CSRF
    r = await api.post(f"{BASE}/proposals/{pid}/accept", headers=ho)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "accepted" and body["risk_level"] == "L3"
    assert (body["outcome"], body["action_status"]) == ("created", "pending_approval")
    assert (await api.post(f"{BASE}/proposals/{pid}/reject", headers=ho)).status_code == 409
    assert await audit_rows(engine, "assistant.proposal.accepted", actor_id=op)


async def test_locks_are_released_on_the_pooled_engine(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    """The app engine pools connections: a returned connection must not keep the advisory
    locks (same user asking again, after a 429 too; another user right after)."""
    user, h = await logged_in(engine, api, "viewer")
    for _ in range(3):
        r = await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)
        assert r.status_code == 200
        assert events(r.text)[-1][1]["flags"] != [{"flag": "queue_timeout"}]
    async with engine.begin() as conn:  # push the user over the limit -> 429 path
        sid = await conn.scalar(
            text("SELECT id FROM assistant_sessions WHERE actor = :a LIMIT 1"),
            {"a": f"user:{user}"},
        )
        for k in range(10):
            await conn.execute(
                text(
                    "INSERT INTO assistant_messages (session_id, role, content) "
                    "VALUES (:s, 'user', :c)"
                ),
                {"s": sid, "c": f"x{k}"},
            )
    assert (await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)).status_code == 429
    _, h2 = await logged_in(engine, api, "viewer")
    r = await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h2)
    assert events(r.text)[-1][1]["flags"] != [{"flag": "queue_timeout"}]
    async with engine.connect() as conn:
        held = await conn.scalar(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = :c"),
            {"c": LOCK_CLASS},
        )
    assert held == 0


async def test_client_going_away_still_persists_and_releases(
    engine: AsyncEngine, enabled: None
) -> None:
    """Cancellation (what Starlette does on disconnect) in the middle of the stream."""
    import asyncio

    from app.assistant import service
    from app.assistant.proposals import Actor
    from app.auth.deps import utcnow
    from app.db.session import dispose_engine, get_engine

    actor = Actor("user", "gone-away", "viewer")
    p = await service.prepare(get_engine(), get_settings(), utcnow(), actor, "q", None, "api")
    first = asyncio.Event()

    async def consume() -> None:  # the API's pattern: the stream is closed when we stop
        async with contextlib.aclosing(service.run(p, utcnow())) as stream:
            async for _ in stream:
                first.set()
                await asyncio.sleep(3600)  # the client stops reading

    task = asyncio.create_task(consume())
    await asyncio.wait_for(first.wait(), 10)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    await dispose_engine()
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT m.status, m.flags FROM assistant_messages m JOIN assistant_sessions s "
                    "ON s.id = m.session_id WHERE s.actor = 'user:gone-away' "
                    "AND m.role = 'assistant'"
                )
            )
        ).one()
        held = await conn.scalar(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = :c"),
            {"c": LOCK_CLASS},
        )
    assert row.status == "error" and row.flags == [{"flag": "aborted"}]
    assert held == 0


async def test_answer_audit_carries_the_answer_hash(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    import hashlib

    _, h = await logged_in(engine, api, "viewer")
    done = events((await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)).text)[-1][1]
    async with engine.connect() as conn:
        d = await conn.scalar(
            text("SELECT details FROM audit_logs WHERE action = 'assistant.answer' "
                 "AND entity_id = :m"), {"m": done["message_id"]},
        )  # fmt: skip
    assert d["answer_sha256"] == hashlib.sha256(done["answer"].encode()).hexdigest()


async def test_status_names_the_assistant_also_when_off(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_NAME", "Boshqa-Nom")
    get_settings.cache_clear()
    try:
        assert (await api.get("/api/v1/assistant-status")).status_code == 401
        await logged_in(engine, api, "viewer")
        body = (await api.get("/api/v1/assistant-status")).json()
        assert body == {
            "name": "Boshqa-Nom",
            "enabled": False,
            "state": "off",
            "model_up": False,
            "busy": False,
            "voice": False,
        }
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def test_status_reports_model_down_busy_and_experiment_pause(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    await logged_in(engine, api, "viewer")
    url = "/api/v1/assistant-status"
    body = (await api.get(url)).json()
    assert (body["state"], body["model_up"], body["busy"]) == ("ready", False, False)
    async with engine.connect() as conn:
        await conn.execute(
            text("SELECT pg_advisory_lock(:c, :k)"), {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        )
        try:
            assert (await api.get(url)).json()["busy"] is True
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock_all()"))
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO experiment_runs (name, mode, plan_sha256) "
                "VALUES ('x', 'detection', 'x')"
            )
        )
    assert (await api.get(url)).json()["state"] == "paused"


async def test_session_list_is_own_only_and_feedback_is_returned(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, h = await logged_in(engine, api, "operator")
    res = await api.post(f"{BASE}/ask", json={"question": "birinchi savol"}, headers=h)
    done = events(res.text)[-1][1]
    assert done["blocks"] == {}  # no model: no tool ran, nothing to cite
    listed = (await api.get(f"{BASE}/sessions")).json()
    assert [(s["id"], s["title"], s["questions"]) for s in listed] == [
        (done["session_id"], "birinchi savol", 1)
    ]
    fb = {"message_id": done["message_id"], "rating": "down", "correction": "aslida boshqa"}
    assert (await api.post(f"{BASE}/feedback", json=fb, headers=h)).status_code == 200
    answer = (await api.get(f"{BASE}/sessions/{done['session_id']}")).json()["messages"][-1]
    assert answer["feedback"] == {"rating": "down", "correction": "aslida boshqa"}
    await logged_in(engine, api, "admin")
    assert (await api.get(f"{BASE}/sessions")).json() == []
    # the text of a stored data block is returned (no model here, so the step is stored by hand),
    # and an admin reading the session does not see the owner's feedback
    step = [{"n": 1, "tool": "list_alerts", "args": {}, "outcome": "ok", "block_id": "d1",
             "rows": "1/1", "text": "a|cpu_high"}]  # fmt: skip
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE assistant_messages SET steps = CAST(:s AS jsonb) WHERE id = :m"),
            {"s": json.dumps(step), "m": done["message_id"]},
        )
    answer = (await api.get(f"{BASE}/sessions/{done['session_id']}")).json()["messages"][-1]
    assert answer["steps"][0]["text"] == "a|cpu_high"
    assert answer["feedback"] is None


# ------------------------------------------------------------------- deleting a conversation


async def _conversation(
    api: httpx.AsyncClient, engine: AsyncEngine, h: dict[str, str]
) -> dict[str, Any]:
    """A real asked question (model off: the real error answer), a rating and a proposal."""
    done = events((await api.post(f"{BASE}/ask", json={"question": "sir-savol"}, headers=h)).text)
    done = done[-1][1]
    await api.post(
        f"{BASE}/feedback", json={"message_id": done["message_id"], "rating": "up"}, headers=h
    )
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO assistant_proposals (session_id, message_id, requested_by, "
                "playbook_key, hostname, server_id, reason, expires_at) SELECT :s, :m, 'x', "
                "'kill_cpu_hog', 'web-01', id, 'r', now() + interval '1 hour' FROM servers LIMIT 1"
            ),
            {"s": done["session_id"], "m": done["message_id"]},
        )
    return done


async def _rows(engine: AsyncEngine, session_id: str) -> dict[str, int]:
    out = {}
    async with engine.connect() as conn:
        for name, sql in {
            "sessions": "SELECT count(*) FROM assistant_sessions WHERE id = :s",
            "messages": "SELECT count(*) FROM assistant_messages WHERE session_id = :s",
            "proposals": "SELECT count(*) FROM assistant_proposals WHERE session_id = :s",
            "feedback": "SELECT count(*) FROM assistant_feedback f JOIN assistant_messages m "
            "ON m.id = f.message_id WHERE m.session_id = :s",
        }.items():
            out[name] = int(await conn.scalar(text(sql), {"s": UUID(session_id)}) or 0)
    return out


async def test_owner_deletes_a_conversation_with_everything_in_it(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None, seeded: None
) -> None:
    user, h = await logged_in(engine, api, "operator")
    keep = await _conversation(api, engine, h)
    gone = await _conversation(api, engine, h)
    sid = gone["session_id"]
    assert await _rows(engine, sid) == {"sessions": 1, "messages": 2, "proposals": 1, "feedback": 1}

    assert (await api.delete(f"{BASE}/sessions/{sid}")).status_code == 403  # no CSRF token
    r = await api.delete(f"{BASE}/sessions/{sid}", headers=h)
    assert r.status_code == 204 and r.content == b""
    assert await _rows(engine, sid) == {"sessions": 0, "messages": 0, "proposals": 0, "feedback": 0}
    assert (await _rows(engine, keep["session_id"]))["messages"] == 2  # the other one is untouched
    assert (await api.get(f"{BASE}/sessions/{sid}")).status_code == 404
    assert (await api.delete(f"{BASE}/sessions/{sid}", headers=h)).status_code == 404

    # the audit says what happened and to which session, and holds no text
    (row,) = await audit_rows(engine, "assistant.session_deleted", actor_id=user)
    assert row.entity_id == sid and row.details == {} and row.entity_type == "assistant_session"


async def test_only_the_owner_may_delete_not_even_an_admin(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    _, h = await logged_in(engine, api, "viewer")
    sid = (await _conversation_no_proposal(api, h))["session_id"]
    for role in ("operator", "admin"):
        _, other = await logged_in(engine, api, role)
        assert (await api.delete(f"{BASE}/sessions/{sid}", headers=other)).status_code == 404
    assert (await _rows(engine, sid))["sessions"] == 1
    assert await audit_rows(engine, "assistant.session_deleted", entity_id=sid) == []
    api.cookies.clear()
    assert (await api.delete(f"{BASE}/sessions/{sid}")).status_code == 401


async def _conversation_no_proposal(api: httpx.AsyncClient, h: dict[str, str]) -> dict[str, Any]:
    r = await api.post(f"{BASE}/ask", json={"question": "q"}, headers=h)
    return events(r.text)[-1][1]


async def test_deleting_works_while_the_assistant_is_off_and_waits_for_a_running_question(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_LLM_URL", CLOSED_PORT)
    get_settings.cache_clear()
    user, h = await logged_in(engine, api, "viewer")
    sid = (await _conversation_no_proposal(api, h))["session_id"]

    # a question of this user is running (its advisory lock is held): the delete is refused
    async with engine.connect() as holder:
        await holder.execute(
            text("SELECT pg_advisory_lock(:c, hashtext(:k))"),
            {"c": LOCK_CLASS, "k": f"user:{user}"},
        )
        try:
            r = await api.delete(f"{BASE}/sessions/{sid}", headers=h)
            assert r.status_code == 409 and "in progress" in r.json()["detail"]
            assert (await _rows(engine, sid))["sessions"] == 1
        finally:
            await holder.execute(
                text("SELECT pg_advisory_unlock(:c, hashtext(:k))"),
                {"c": LOCK_CLASS, "k": f"user:{user}"},
            )
    monkeypatch.undo()
    get_settings.cache_clear()
    assert get_settings().assistant_enabled is False  # the default: every other call is a 404
    assert (await api.get(f"{BASE}/sessions/{sid}")).status_code == 404
    assert (await api.delete(f"{BASE}/sessions/{sid}", headers=h)).status_code == 204
    assert (await _rows(engine, sid))["sessions"] == 0
