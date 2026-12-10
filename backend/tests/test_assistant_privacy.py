"""The audit keeps no question or answer text (Stage 11b): new rows carry hashes, the migration
rewrites old rows, and an error message never carries the bound values."""

import hashlib
import importlib.util
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import service
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine
from tests.api_helpers import audit_rows, logged_in
from tests.test_assistant_api import BASE, events

SECRET_Q = "yashirin-savol-matni sirli-xost"
VERSION = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0012_audit_text_to_hash.py"
)


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ASSISTANT_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_LLM_URL", "http://127.0.0.1:9")  # closed: the real error answer
    monkeypatch.setenv("ASSISTANT_EMBED_URL", "http://127.0.0.1:9")
    get_settings.cache_clear()
    try:
        yield
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_audit_helpers_keep_identifiers_and_hash_free_text() -> None:
    args = {"hostname": "web-01", "reason": "bu model yozgan matn", "since_hours": 3}
    assert service.audit_args(args) == {
        "hostname": "web-01",
        "since_hours": 3,
        "reason_sha256": sha("bu model yozgan matn"),
    }
    assert service.audit_args({}) == {}
    flags = [{"flag": "unknown_host", "hosts": ["mail-01"]}, {"flag": "truncated"}]
    assert service.audit_flags(flags) == ["unknown_host", "truncated"]


async def test_new_audit_rows_hold_hashes_not_text(
    api: httpx.AsyncClient, engine: AsyncEngine, enabled: None
) -> None:
    user, h = await logged_in(engine, api, "operator")
    r = await api.post(f"{BASE}/ask", json={"question": SECRET_Q}, headers=h)
    done = events(r.text)[-1][1]
    assert done["flags"][0]["flag"] == "llm_unavailable"  # the real error answer

    (ask,) = await audit_rows(engine, "assistant.ask", actor_id=user)
    assert ask.details == {
        "session_id": done["session_id"],
        "channel": "api",
        "question_sha256": sha(SECRET_Q),
        "question_length": len(SECRET_Q),
    }
    (answer,) = await audit_rows(engine, "assistant.answer", actor_id=user)
    assert answer.details["flags"] == ["llm_unavailable"]
    # nothing the user typed, anywhere in what this user's audit rows hold
    async with engine.connect() as conn:
        dump = (
            await conn.execute(
                text("SELECT details::text FROM audit_logs WHERE actor_id = :u"), {"u": user}
            )
        ).scalars().all()  # fmt: skip
    assert dump and not any("yashirin" in d or "sirli" in d for d in dump)
    # ... while the conversation (which the user can delete) still holds it
    got = await api.get(f"{BASE}/sessions/{done['session_id']}")
    assert got.json()["messages"][0]["content"] == SECRET_Q


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("m0012", VERSION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _old_row(engine: AsyncEngine, action: str, details: dict[str, Any], entity: str) -> int:
    async with engine.begin() as conn:
        rid = await conn.scalar(
            text(
                "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
                "details) VALUES ('user', 'old-user', :a, 'assistant_message', :e, "
                "CAST(:d AS jsonb)) RETURNING id"
            ),
            {"a": action, "e": entity, "d": json.dumps(details)},
        )
    assert isinstance(rid, int)
    return rid


async def _details(engine: AsyncEngine, rid: int) -> dict[str, Any]:
    async with engine.connect() as conn:
        value = await conn.scalar(text("SELECT details FROM audit_logs WHERE id = :i"), {"i": rid})
    assert isinstance(value, dict)
    return value


async def _rewrite(engine: AsyncEngine) -> None:
    """What upgrade() does, on the test database (upgrade() itself needs an Alembic context)."""
    async with engine.begin() as conn:
        await conn.execute(
            text("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_append_only")
        )
        for statement in _migration().REWRITE:
            await conn.execute(text(statement))
        await conn.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_append_only"))


async def test_migration_rewrites_old_rows_and_is_safe_to_run_twice(engine: AsyncEngine) -> None:
    full = "to'liq savol " * 40  # 520 characters: the old audit kept only the first 300
    async with engine.begin() as conn:
        sid = await conn.scalar(
            text(
                "INSERT INTO assistant_sessions (actor, role, channel) VALUES "
                "('user:old-user', 'viewer', 'api') RETURNING id"
            )
        )
        mid = await conn.scalar(
            text(
                "INSERT INTO assistant_messages (session_id, role, content) "
                "VALUES (:s, 'user', :c) RETURNING id"
            ),
            {"s": sid, "c": full},
        )
    kept = await _old_row(
        engine, "assistant.ask", {"session_id": str(sid), "channel": "api", "question": full[:300]},
        str(mid),
    )  # fmt: skip
    orphan = await _old_row(  # its message was deleted by the owner: only 300 characters remain
        engine, "assistant.ask", {"channel": "api", "question": "yetim savol"}, str(uuid4())
    )
    step = await _old_row(
        engine, "assistant.step",
        {"n": 1, "tool": "cannot_do", "args": {"reason": "model matni", "hostname": "web-01"},
         "outcome": "ok"}, str(mid),
    )  # fmt: skip
    answer = await _old_row(
        engine, "assistant.answer",
        {"status": "ok", "flags": [{"flag": "unknown_host", "hosts": ["mail-01"]}, {"flag": "x"}],
         "citations": ["d1"]}, str(mid),
    )  # fmt: skip

    await _rewrite(engine)
    after = [await _details(engine, i) for i in (kept, orphan, step, answer)]
    assert after[0] == {
        "session_id": str(sid), "channel": "api",
        "question_sha256": sha(full), "question_length": len(full),
    }  # fmt: skip  # the FULL question: the same value new rows carry
    assert after[1] == {
        "channel": "api",
        "question_sha256": sha("yetim savol"),
        "question_length": 11,
    }
    assert after[2]["args"] == {"hostname": "web-01", "reason_sha256": sha("model matni")}
    assert after[3]["flags"] == ["unknown_host", "x"] and after[3]["citations"] == ["d1"]
    assert "mail-01" not in json.dumps(after) and "model matni" not in json.dumps(after)

    await _rewrite(engine)  # nothing is left to rewrite, nothing changes
    assert [await _details(engine, i) for i in (kept, orphan, step, answer)] == after

    # the audit is append-only again
    with pytest.raises(DBAPIError, match="append-only"):
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE audit_logs SET details = '{}' WHERE id = :i"), {"i": kept}
            )


async def test_an_error_does_not_carry_the_bound_values(engine: AsyncEngine) -> None:
    """A database error is logged with its traceback: it must not repeat a typed question."""
    try:
        with pytest.raises(DBAPIError) as caught:
            async with get_engine().connect() as conn:
                await conn.execute(
                    text("INSERT INTO assistant_messages (content) VALUES (:q)"), {"q": SECRET_Q}
                )
        assert "yashirin" not in str(caught.value) and "[parameters" not in str(caught.value)
    finally:
        await dispose_engine()
