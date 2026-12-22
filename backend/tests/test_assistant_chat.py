"""Stage 12c: the real API and Postgres, including a reproducible development measurement."""

import json
import os
import statistics
import time
from collections import defaultdict
from datetime import UTC, datetime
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


def dev_items() -> list[dict[str, Any]]:
    return [json.loads(line) for line in DEV.read_text().splitlines()]


def measure(results: dict[str, list[tuple[bool, float]]]) -> None:
    print("group correct/total median_ms max_ms")
    for group, samples in results.items():
        durations = [ms for _, ms in samples]
        print(
            f"{group} {sum(ok for ok, _ in samples)}/{len(samples)} "
            f"{statistics.median(durations):.1f} {max(durations):.1f}"
        )
    assert all(ok for samples in results.values() for ok, _ in samples), results


def flags(done: dict[str, Any]) -> set[str]:
    return {flag["flag"] for flag in done["flags"]}


def routed_to_model(done: dict[str, Any]) -> bool:
    return (
        "llm_unavailable" in flags(done)
        and "prompt_version" in done["metrics"]
        and "glossary" not in flags(done)
    )


@pytest.mark.usefixtures("enabled")
async def test_chat_dev(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_NAME", "Navbatchi")
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_COUNT", "50")
    monkeypatch.setenv("ASSISTANT_KNOWLEDGE_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_MEMORY_TURNS", "4")
    monkeypatch.setenv("ASSISTANT_TOOL_TOKEN_BUDGET", "600")
    get_settings.cache_clear()
    await seed(engine)
    await _knowledge(engine, "MTTD", "Aniqlashgacha o'tgan o'rtacha vaqt.", "approved")
    filler = "Tartib tafsiloti. " * 40
    await _knowledge(
        engine,
        "Playbook ta'rifi",
        "Oldindan belgilangan javob amallari ketma-ketligi. " + filler,
        "approved",
    )
    await _knowledge(
        engine,
        "Eskalasiyalash ta'rifi",
        "Insidentni navbatdagi mas'ulga o'tkazish. " + filler,
        "approved",
    )
    await _knowledge(engine, "Kill switch", "Bu hali qoralama.", "draft")
    await _knowledge(engine, "Paket buferi", "Bu matn eskirgan.", "retired")
    _, headers = await logged_in(engine, api, "viewer")

    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    items = dev_items()
    async with engine.begin() as lock:
        await lock.execute(
            text("SELECT pg_advisory_xact_lock(:c, :k)"), {"c": LOCK_CLASS, "k": GLOBAL_KEY}
        )
        for item in (i for i in items if "contains" in i):
            start = time.perf_counter()
            done = await ask(api, headers, question=item["question"])
            elapsed = (time.perf_counter() - start) * 1000
            group = item["group"]
            glossary = group in {"glossary", "long_glossary"}
            correct = (
                done["status"] == "ok"
                and item["contains"] in done["answer"]
                and done["metrics"]["model_steps"] == 0
                and not done["insufficient_data"]
                and bool(done["citations"]) == glossary
                and elapsed <= 2000
            )
            if glossary:
                correct &= "\n\nManba" in done["answer"] and "k1" in done["blocks"]
                assert 0 < done["steps"][0]["tokens"] <= 600
            if group == "long_glossary":
                correct &= "knowledge_excerpt" in flags(done) and done["steps"][0]["rows"] == "1/1"
            results[group].append((correct, elapsed))

        # A glossary miss must acquire the ordinary queue before calling the model.
        for item in (i for i in items if i["group"] in {"missing", "live"}):
            done = await ask(api, headers, question=item["question"])
            assert flags(done) == {"queue_timeout"} and not done["steps"], item["question"]

    session_id = None
    for item in (i for i in items if "contains" not in i and i["group"] != "topic_mismatch"):
        group, question = item["group"], item["question"]
        start = time.perf_counter()
        if group in {"memory", "memory_seed"}:
            done = await ask(api, headers, question=question, session_id=session_id)
            session_id = done["session_id"]
            correct = (
                done["status"] == "ok"
                and done["insufficient_data"]
                and "knowledge_intent" in flags(done)
                and done["metrics"].get("memory_host") == item.get("host")
            )
        else:
            done = await ask(api, headers, question=question)
            correct = routed_to_model(done) and "memory_host" not in done["metrics"]
        results[group].append((correct, (time.perf_counter() - start) * 1000))

    # Give selection a conflicting history and check that it still owns its scope.
    for item in (i for i in items if i["group"] == "selection"):
        start = time.perf_counter()
        done = await ask(api, headers, question=item["question"], session_id=session_id)
        results["selection"].append(
            (
                routed_to_model(done) and "memory_host" not in done["metrics"],
                (time.perf_counter() - start) * 1000,
            )
        )

    measure(results)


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
    follow = await ask(
        api, headers, question="Oʻsha serverda jami nechta alert bor?", session_id=sid
    )
    assert follow["metrics"]["memory_used"] is True
    assert follow["flags"][0]["flag"] == "llm_unavailable"
    after_limit = await ask(api, headers, question="Unda disk bo\u2018shmi?", session_id=sid)
    assert routed_to_model(after_limit) and "memory_host" not in after_limit["metrics"]
    new_session = await ask(api, headers, question="U ishlayaptimi?")
    # Nothing earlier in this session: ask, do not let the model pick a server.
    assert new_session["insufficient_data"] and "Qaysi server" in new_session["answer"]
    assert "memory_host" not in new_session["metrics"] and not new_session["steps"]

    multi = await ask(api, headers, question="web-01 va db-01 holati qanday?")
    ambiguous = await ask(
        api, headers, question="Unda disk bo'shmi?", session_id=multi["session_id"]
    )
    assert ambiguous["insufficient_data"] and "Qaysi server" in ambiguous["answer"]
    assert "memory_host" not in ambiguous["metrics"]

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
    assert previous_host((("web-01 va db-01", ""), ("web-01", "")), hosts) == (None, True)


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


@pytest.mark.parametrize(
    "selection",
    [
        "Eng ko'p alert bergan server qaysi va uning CPU si qancha?",
        "Qaysi server ishlamayapti va uning alertlari qanday?",
        "Qaysi faol server jim va uning oxirgi metrikasi nima?",
        "Barcha serverlarni uning alertlari bilan solishtir.",
        "Har bir serverning alertlarini va uning CPU sini ayt.",
        "Serverlar ro'yxati va uning metrikalari.",
    ],
)
def test_selection_supersedes_history(selection: str) -> None:
    assert intent.reference(selection)
    assert not intent.uses_history(selection)
    assert intent.uses_history("Unda qaysi alertlar bor?")
    assert intent.uses_history("Eng ko'p alert o'sha serverda qaysi qoidadan kelgan?")


@pytest.mark.usefixtures("enabled")
@pytest.mark.assistant_model
async def test_chat_dev_topic_mismatches(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.assistant.llm import LlmClient

    url = os.environ.get("AEGIS_CHAT_DEV_EMBED_URL")
    if not url or not await LlmClient(url).health():
        pytest.skip("set AEGIS_CHAT_DEV_EMBED_URL to the real embedding server")
    monkeypatch.setenv("ASSISTANT_EMBED_URL", url)
    monkeypatch.setenv("ASSISTANT_KNOWLEDGE_ENABLED", "true")
    get_settings.cache_clear()
    await seed(engine)
    items = [i for i in dev_items() if i["group"] == "topic_mismatch"]
    client = LlmClient(url)
    for item in items:
        title, body = item["note_title"], item["note_body"]
        (vector,) = await client.embed([f"search_document: {title}. {body}"])
        await _knowledge(engine, title, body, "approved", vector)

    _, headers = await logged_in(engine, api, "viewer")
    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for item in items:
        start = time.perf_counter()
        done = await ask(api, headers, question=item["question"])
        result = (
            done["status"] == "ok"
            and done["insufficient_data"]
            and not done["citations"]
            and "knowledge_intent" in flags(done)
            and done["metrics"]["model_steps"] == 0
            and done["steps"][0]["rows"] == "0/0"
        )
        results["topic_mismatch"].append((result, (time.perf_counter() - start) * 1000))
    measure(results)


@pytest.mark.usefixtures("enabled")
@pytest.mark.assistant_model
async def test_chat_dev_live_model(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.assistant.llm import LlmClient

    url = os.environ.get("AEGIS_CHAT_DEV_LLM_URL")
    if not url or not await LlmClient(url).health():
        pytest.skip("set AEGIS_CHAT_DEV_LLM_URL to the real chat model")
    monkeypatch.setenv("ASSISTANT_LLM_URL", url)
    get_settings.cache_clear()
    await seed(engine, datetime.now(UTC))
    _, headers = await logged_in(engine, api, "viewer")
    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    live_tools = {
        "get_incident",
        "list_incidents",
        "list_alerts",
        "get_server_status",
        "get_metric_summary",
    }
    calls = completed = 0
    for item in (i for i in dev_items() if i["group"] == "live"):
        start = time.perf_counter()
        done = await ask(api, headers, question=item["question"])
        result = "glossary" not in flags(done) and "prompt_version" in done["metrics"]
        completed += done["status"] == "ok"
        tools = [step["tool"] for step in done["steps"] if step.get("block")]
        calls += any(tool in live_tools for tool in tools)
        print(f"live model {item['question']!r}: {done['status']}, tools={tools}")
        results["live_model_route"].append((result, (time.perf_counter() - start) * 1000))
    total = len(results["live_model_route"])
    print(f"live tool evidence {calls}/{total}; completed answers {completed}/{total}")
    measure(results)


@pytest.mark.usefixtures("enabled")
async def test_unresolved_reference_can_read_but_cannot_propose(
    api: httpx.AsyncClient, engine: AsyncEngine
) -> None:
    from uuid import UUID

    from app.assistant import proposals, tools
    from app.assistant.llm import LlmClient
    from app.assistant.orchestrator import Orchestrator, host_scope
    from tests.assistant_helpers import playbooks, ro_conn, tool_ctx

    await seed(engine)
    await playbooks(engine)
    username, headers = await logged_in(engine, api, "operator")
    turn = await ask(api, headers, question="Assalom")
    sid = UUID(turn["session_id"])
    settings = get_settings()
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)

        async def propose(args: tools.ProposeAction) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            return await proposals.create(
                engine, ro, settings, NOW, Actor("user", username, "operator"), sid, args
            )

        ctx.propose = propose
        orch = Orchestrator(settings, LlmClient(settings.assistant_llm_url), ctx, lambda _: None)
        result = await orch.run(
            "O'sha serverda umumiy CPU yuklamasini kamaytirish uchun amal taklif qil.", NOW
        )
        assert result.insufficient_data and "Qaysi server" in result.answer
        assert not result.steps and ctx.propose is None
        live = tools.validate_args("get_server_status", {"hostname": "web-01"}, ctx.enums)
        observed = await tools.run_tool(ctx, "get_server_status", live)
        assert observed.block and "web-01" in observed.block.text
        request = tools.validate_args("list_alerts", {}, ctx.enums)
        for first in (True, False):
            scoped, _ = host_scope(
                "list_alerts",
                request,
                ["web-01"],
                "O'sha serverda jami nechta alert bor?",
                first=first,
                inferred=True,
            )
            assert isinstance(scoped, tools.ListAlerts) and scoped.hostname == "web-01"
        action = tools.validate_args(
            "propose_action",
            {
                "playbook_key": "kill_cpu_hog",
                "hostname": "web-01",
                "reason": "CPU alert",
            },
            ctx.enums,
        )
        with pytest.raises(tools.ToolRefused, match="amal taklif qilishga ruxsat"):
            await tools.run_tool(ctx, "propose_action", action)
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM assistant_proposals")) == 0
