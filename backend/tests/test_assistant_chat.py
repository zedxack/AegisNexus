"""Stage 12c: the real API and Postgres, including a reproducible development measurement."""

import json
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import intent, service
from app.assistant.format import render_excerpt, utf8_bytes
from app.assistant.orchestrator import previous_host
from app.assistant.proposals import Actor
from app.assistant.service import GLOBAL_KEY, LOCK_CLASS
from app.core.config import get_settings
from tests.api_helpers import logged_in, make_user
from tests.assistant_helpers import NOW, seed
from tests.test_assistant_api import BASE, enabled, events  # noqa: F401
from tests.test_assistant_knowledge import _knowledge

DEV = Path(__file__).resolve().parents[2] / "docs/assistant/eval/chat-dev/items.jsonl"


@pytest.mark.usefixtures("enabled")
async def test_chat_dev(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("ASSISTANT_NAME", "Navbatchi")
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_COUNT", "10")
    monkeypatch.setenv("ASSISTANT_KNOWLEDGE_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_TOOL_TOKEN_BUDGET", "600")
    get_settings.cache_clear()
    await _knowledge(engine, "MTTD", "Aniqlashgacha o'tgan o'rtacha vaqt.", "approved")
    body = "Oldindan belgilangan javob amallari ketma-ketligi. " + "Tartib tafsiloti. " * 40
    await _knowledge(engine, "Playbook ta'rifi", body, "approved")
    await _knowledge(engine, "Kill switch", "Bu hali qoralama.", "draft")
    await _knowledge(engine, "Paket buferi", "Bu matn eskirgan.", "retired")
    _, headers = await logged_in(engine, api, "viewer")

    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    async with engine.begin() as lock:
        await lock.execute(
            text("SELECT pg_advisory_xact_lock(:c, :k)"), {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        )
        # Stay below the configured per-user quota by using two distinct authenticated users.
        for n, line in enumerate(DEV.read_text().splitlines()):
            if n == 8:
                _, headers = await logged_in(engine, api, "viewer")
            item = json.loads(line)
            start = time.perf_counter()
            response = await api.post(
                f"{BASE}/ask", json={"question": item["question"]}, headers=headers
            )
            elapsed = (time.perf_counter() - start) * 1000
            assert response.status_code == 200
            done = events(response.text)[-1][1]
            group = item["group"]
            correct = (
                done["status"] == "ok"
                and item["contains"] in done["answer"]
                and done["metrics"]["model_steps"] == 0
                and done["insufficient_data"] == (group == "missing")
                and bool(done["citations"]) == (group == "glossary")
            )
            if group == "glossary":
                correct &= "\n\nManba" in done["answer"] and "k1" in done["blocks"]
                assert 0 < done["steps"][0]["tokens"] <= 600
            if item["question"].startswith("Playbook"):
                assert any(f["flag"] == "knowledge_excerpt" for f in done["flags"])
                assert done["steps"][0]["rows"] == "1/1"
            results[group].append((correct, elapsed))

    print("group correct/total median_ms max_ms")
    for group, samples in results.items():
        durations = [ms for _, ms in samples]
        print(
            f"{group} {sum(ok for ok, _ in samples)}/{len(samples)} "
            f"{statistics.median(durations):.1f} {max(durations):.1f}"
        )
    assert all(ok and ms <= 2000 for samples in results.values() for ok, ms in samples)


async def ask(api: httpx.AsyncClient, headers: dict[str, str], **body: Any) -> dict[str, Any]:
    response = await api.post(f"{BASE}/ask", json=body, headers=headers)
    assert response.status_code == 200
    return events(response.text)[-1][1]


@pytest.mark.usefixtures("enabled")
async def test_memory_is_bounded_and_scoped(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_MEMORY_TURNS", "1")
    get_settings.cache_clear()
    await seed(engine)
    _, headers = await logged_in(engine, api, "viewer")
    first = await ask(api, headers, question="Assalom")
    sid = first["session_id"]
    # Historic completed turn from the existing transcript format.
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO assistant_messages (session_id, role, content) VALUES "
                "(CAST(:s AS uuid), 'user', 'web-01 holati qanday?'), "
                "(CAST(:s AS uuid), 'assistant', 'web-01 holati tekshirildi.')"
            ),
            {"s": sid},
        )
    follow = await ask(api, headers, question="Oʻsha serverda RAM qancha?", session_id=sid)
    assert follow["metrics"]["memory_used"] is True
    assert follow["flags"][0]["flag"] == "llm_unavailable"
    after_limit = await ask(api, headers, question="Unda disk bo\u2018shmi?", session_id=sid)
    assert after_limit["insufficient_data"] and "Qaysi server" in after_limit["answer"]
    new_session = await ask(api, headers, question="U ishlayaptimi?")
    assert new_session["insufficient_data"] and "Qaysi server" in new_session["answer"]

    _, other_headers = await logged_in(engine, api, "viewer")
    response = await api.post(
        f"{BASE}/ask",
        json={"question": "U ishlayaptimi?", "session_id": sid},
        headers=other_headers,
    )
    assert response.status_code == 404


def test_only_the_current_subject_can_supply_knowledge() -> None:
    topics = intent.load(get_settings().assistant_intent_file).knowledge
    hosts = ("web-01", "db-01")
    assert not topics.note_answers(
        "web-01 zaxira nusxasi qancha saqlanadi?",
        "web-01 sertifikati necha kun saqlanadi?",
        hosts,
    )
    assert not topics.note_answers(
        "web-01 CPU ko'tarilishi normalmi?",
        "web-01 RAM to'lishi normal holat.",
        hosts,
    )
    assert topics.note_answers(
        "web-01 CPU ko'tarilishi normalmi?",
        "web-01 CPU ko'tarilishi normal holat.",
        hosts,
    )
    assert not topics.note_answers(
        "web-01 da tarmoq uzilishi normalmi?",
        "web-01 da xizmatga ulanishdagi kechikish normal holat.",
        hosts,
    )
    assert not topics.note_answers(
        "web-01 da nginx qayta ishga tushirish tartibi qanday?",
        "web-01 da PostgreSQL uchun qayta ishga tushirish tartibi mavjud.",
        hosts,
    )
    assert not topics.note_answers(
        "web-01 da deploydan keyin CPU ko'tarilishi normalmi?",
        "web-01 da zaxira nusxa paytida CPU ko'tarilishi normal holat.",
        hosts,
    )
    assert not topics.note_answers(
        "web-01 da nginx TLS sertifikati qachon yangilanadi?",
        "web-01 PostgreSQL TLS sertifikati har oy yangilanadi.",
        hosts,
    )
    assert previous_host((("web-01 va db-01", ""), ("web-01", "")), hosts) is None


async def test_oversized_first_of_two_notes_yields_a_nonempty_budgeted_excerpt() -> None:
    block, excerpt = await render_excerpt(
        "k1",
        {"tool": "search_knowledge"},
        "Asosiy gap. " * 100,
        lambda value: f"Manba|{value}",
        600,
        utf8_bytes,
        total=2,
    )
    assert block and 0 < block.tokens <= 600
    assert block.rows_shown == 1 and block.rows_total == 2 and block.excerpt
    assert excerpt.startswith("Asosiy gap.") and excerpt.endswith("…")


@pytest.mark.assistant_model
async def test_long_notes_are_cropped_and_off_topic_notes_are_excluded(engine: AsyncEngine) -> None:
    from app.assistant.llm import LlmClient, LlmUnavailable
    from app.assistant.tools import SearchKnowledge, search_knowledge
    from tests.assistant_helpers import ro_conn, tool_ctx

    settings = get_settings()
    embedder = LlmClient(settings.assistant_embed_url, timeout=20)
    topic = "web-01 qoidalari"
    body = "Xizmat tafsiloti. " * 39 + "web-01 protsessori uchun normal holat."
    wrong_title = "web-01 RAM normal holat"
    wrong_body = "web-01 RAM uchun normal holat."
    try:
        correct, wrong = await embedder.embed(
            [
                f"search_document: {topic}. {body}",
                f"search_document: {wrong_title}. {wrong_body}",
            ]
        )
    except LlmUnavailable:
        pytest.skip("no embedding server (make assistant-up)")
    await seed(engine)
    await _knowledge(engine, topic, body, "approved", correct)
    await _knowledge(engine, wrong_title, wrong_body, "approved", wrong)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.settings = settings.model_copy(update={"knowledge_min_cosine": 0.0})
        ctx.embedder = embedder
        q = "web-01 da protsessor yuklamasi normalmi?"
        result = await search_knowledge(ctx, SearchKnowledge(query=q))
    assert result.block and result.block.excerpt
    assert result.block.rows_shown == result.block.rows_total == 1
    assert "web-01 protsessori uchun normal holat" in result.block.text
    assert "RAM" not in result.block.text
    assert "Xizmat tafsiloti" not in result.block.text


async def test_telegram_followup_resumes_only_the_linked_users_channel(engine: AsyncEngine) -> None:
    settings = get_settings().model_copy(
        update={
            "assistant_enabled": True,
            "assistant_llm_url": "http://127.0.0.1:9",
            "assistant_memory_turns": 4,
        }
    )
    alice_id, alice_name = await make_user(engine, "viewer")
    bob_id, bob_name = await make_user(engine, "viewer")
    alice = Actor("user", alice_name, "viewer", alice_id)
    bob = Actor("user", bob_name, "viewer", bob_id)

    async def exchange(actor: Actor, question: str, channel: str = "telegram") -> str:
        p = await service.prepare(engine, settings, NOW, actor, question, None, channel)
        async for event in service.run(p, NOW):
            if event.kind == "done":
                return str(event.data["session_id"])
        raise AssertionError("missing done event")

    alice_telegram = await exchange(alice, "Assalom")
    alice_web = await exchange(alice, "Assalom", "api")
    bob_telegram = await exchange(bob, "Assalom")
    assert len({alice_telegram, alice_web, bob_telegram}) == 3
    assert await exchange(alice, "O'sha serverda CPU qancha?") == alice_telegram
    assert await exchange(bob, "U ishlayaptimi?") == bob_telegram


@pytest.mark.usefixtures("enabled")
async def test_failed_turn_does_not_restore_an_older_server(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_MEMORY_TURNS", "2")
    get_settings.cache_clear()
    await seed(engine)
    _, headers = await logged_in(engine, api, "viewer")
    first = await ask(api, headers, question="Assalom")
    sid = first["session_id"]
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO assistant_messages (session_id, role, content) VALUES "
                "(CAST(:s AS uuid), 'user', 'web-01 holati qanday?'), "
                "(CAST(:s AS uuid), 'assistant', 'web-01 holati tekshirildi.')"
            ),
            {"s": sid},
        )
    failed = await ask(api, headers, question="db-01 holati qanday?", session_id=sid)
    assert failed["status"] == "error"
    follow = await ask(api, headers, question="Unda disk qancha?", session_id=sid)
    assert follow["metrics"]["memory_host"] == "db-01"
