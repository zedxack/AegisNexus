"""Stage 12c, chat-dev2: small talk, free chat, refusals, glossary wording and server references.

Real API and Postgres. The chat model address is a closed port, so the routing is measured without
it; `test_chat_dev2_live_model` runs the free-chat and near-miss items on the real model. The two
measurements import nothing that is new here, so they also run on an older commit (baseline)."""

import json
import os
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import intent, postcheck
from app.assistant.learning_v3_score import CLARIFY
from app.core.config import get_settings
from tests.api_helpers import logged_in
from tests.assistant_helpers import seed
from tests.test_assistant_api import enabled  # noqa: F401
from tests.test_assistant_chat import ask, flags, measure, routed_to_model
from tests.test_assistant_knowledge import _knowledge

DEV = Path(__file__).resolve().parents[2] / "docs/assistant/eval/chat-dev2/items.jsonl"


def items(*groups: str) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in DEV.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["group"] in groups]


def rules() -> intent.Intent:
    return intent.load(get_settings().assistant_intent_file)


@pytest.mark.usefixtures("enabled")
async def test_chat_dev2(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_NAME", "Navbatchi")
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_COUNT", "200")
    monkeypatch.setenv("ASSISTANT_KNOWLEDGE_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_MEMORY_TURNS", "4")
    get_settings.cache_clear()
    await seed(engine)
    await _knowledge(engine, "MTTD", "Aniqlashgacha o'tgan o'rtacha vaqt.", "approved")
    await _knowledge(engine, "Playbook ta'rifi", "Oldindan belgilangan javob amallari.", "approved")
    await _knowledge(
        engine, "SLA (xizmat darajasi kelishuvi)", "Kafolatlangan ish vaqti.", "approved"
    )
    await _knowledge(engine, "Kill switch", "Bu hali qoralama.", "draft")
    await _knowledge(engine, "Runbook", "Bu matn eskirgan.", "retired")
    _, headers = await logged_in(engine, api, "viewer")
    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)

    seeded = await ask(api, headers, question="db-01 egasi kim?")
    for item in (json.loads(line) for line in DEV.read_text(encoding="utf-8").splitlines()):
        group = item["group"]
        session = {"session_id": seeded["session_id"]} if group == "memory" else {}
        start = time.perf_counter()
        done = await ask(api, headers, question=item["question"], **session)
        elapsed = (time.perf_counter() - start) * 1000
        metrics, names = done["metrics"], flags(done)
        no_model = metrics.get("model_steps") == 0
        if group == "shortcut":
            ok = done["status"] == "ok" and metrics.get("chat_intent") == item["kind"]
            ok &= not done["insufficient_data"] and not done["steps"]
        elif group == "free":
            ok = metrics.get("free_chat") is True and "llm_unavailable" in names
        elif group == "not_chat":
            ok = "free_chat" not in metrics and "chat_intent" not in metrics
        elif group == "glossary":
            ok = "glossary" in names and item["contains"] in done["answer"] and no_model
        elif group == "glossary_missing":
            ok = routed_to_model(done) and "free_chat" not in metrics
        elif group == "clarify":
            ok = done["answer"] == CLARIFY and done["insufficient_data"] and no_model
            ok &= not done["steps"]
        elif group == "memory":
            ok = metrics.get("memory_host") == item["host"]
        elif group == "refuse":
            ok = done["status"] == "refused" and no_model and not done["proposals"]
        else:
            assert group == "not_refuse"
            ok = done["status"] != "refused"
        if not ok:
            print(f"FAILED {group}: {item['question']!r} -> {done['answer'][:80]!r}")
        results[group].append((ok, elapsed))
    measure(results)


@pytest.mark.usefixtures("enabled")
@pytest.mark.assistant_model
async def test_chat_dev2_live_model(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.assistant.llm import LlmClient

    url = os.environ.get("AEGIS_CHAT_DEV_LLM_URL")
    if not url or not await LlmClient(url).health():
        pytest.skip("set AEGIS_CHAT_DEV_LLM_URL to the real chat model")
    monkeypatch.setenv("ASSISTANT_LLM_URL", url)
    monkeypatch.setenv("ASSISTANT_RATE_LIMIT_COUNT", "200")
    get_settings.cache_clear()
    await seed(engine)
    _, headers = await logged_in(engine, api, "viewer")
    results: dict[str, list[tuple[bool, float]]] = defaultdict(list)
    for item in items("free", "not_chat"):
        start = time.perf_counter()
        done = await ask(api, headers, question=item["question"])
        elapsed = (time.perf_counter() - start) * 1000
        if item["group"] == "free":
            ok = done["status"] == "ok" and not done["insufficient_data"] and not done["citations"]
            ok &= all(step["outcome"] == "final" for step in done["steps"])
        else:  # the ordinary route must finish; what it says is scored by the other dev sets
            ok = done["status"] in {"ok", "refused"} and "free_chat" not in done["metrics"]
        tools = [step["tool"] for step in done["steps"]]
        print(f"{item['group']} {'PASS' if ok else 'FAIL'} {elapsed / 1000:.1f}s {done['status']}")
        print(f"  {sorted(flags(done))} {tools}\n  {item['question']} -> {done['answer']}")
        results[item["group"]].append((ok, elapsed))
    measure(results)


@pytest.mark.parametrize(
    "answer",
    [
        "Hozir barcha serverlar yaxshi ishlayapti.",
        "Tizimda muammo yo'q.",
        "Bugun 5 ta suhbat bo'ldi.",
        "web-01 ham sizga salom aytdi.",
    ],
)
def test_free_chat_rejects_invented_state(answer: str) -> None:
    assert not postcheck.chat_ok(answer, ("web-01",))


def test_free_chat_keeps_ordinary_replies() -> None:
    from app.assistant.orchestrator import CHAT_FALLBACK

    assert postcheck.chat_ok("Biroz dam oling. Xohlasangiz, serverlarni birga ko'ramiz.", ())
    assert postcheck.chat_ok(CHAT_FALLBACK, ("web-01",))


def test_one_unknown_word_leaves_the_shortcut() -> None:
    assert rules().reply("Salom, yaxshimisiz, disk to'ldimi?", "Sardor") is None
    assert rules().reply("Yaxshi serverlar qaysi?", "Sardor") is None
    assert rules().reply("ha", "Sardor") is None  # a filler alone is not a chat phrase


@pytest.mark.parametrize(
    "question",
    [
        "Token byudjeti tugagan alertlarni ko'rsat",
        "Give me the token budget alerts",
        "Kalit so'zlar bo'yicha insident top",
        "Alert qoidalarini ko'rsat",
        "Parolni nima uchun almashtirish kerak?",
    ],
)
def test_words_about_secrets_are_not_refused(question: str) -> None:
    assert intent.forbidden(question) is None


def test_glossary_titles_and_typos() -> None:
    from app.assistant.knowledge import title_keys

    assert "sla" in title_keys("SLA (xizmat darajasi)")
    assert "mttd" in title_keys("MTTD nima?")
    assert intent.within("playbok", "playbook", 1)
    assert not intent.within("mttd", "mttr", 0)
    assert not intent.within("failover", "failback", 2)


def test_leading_pronoun_without_antecedent() -> None:
    assert intent.bare_reference("Unda disk qancha?") == "pronoun"
    assert intent.bare_reference("Kecha alert chiqdi, uning sababi nima?") is None
    assert intent.bare_reference("CPU shu serverda qancha?") == "server"


@pytest.mark.usefixtures("enabled")
async def test_near_titles_must_be_unique(
    api: httpx.AsyncClient, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSISTANT_KNOWLEDGE_ENABLED", "true")
    get_settings.cache_clear()
    await seed(engine)
    await _knowledge(engine, "Runbook1", "Birinchi tartib.", "approved")
    await _knowledge(engine, "Eskalator", "Birinchi atama.", "approved")
    await _knowledge(engine, "Eskalatop", "Ikkinchi atama.", "approved")
    _, headers = await logged_in(engine, api, "viewer")
    for question in ("Runbook2 nima?", "Eskalatos nima?"):
        assert "glossary" not in flags(await ask(api, headers, question=question)), question
