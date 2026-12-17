"""Stage 12b: knowledge/action intent, knowledge-only answers, insufficient_data vs cannot_do."""

from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import intent
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import Event, Orchestrator
from app.core.config import get_settings
from tests.assistant_helpers import NOW, ro_conn, seed, tool_ctx
from tests.test_assistant_knowledge import _knowledge

STATUS_TOOLS = {"get_server_status", "get_metrics", "list_alerts", "list_incidents", "get_incident"}


def _intent() -> intent.Intent:
    return intent.load(get_settings().assistant_intent_file)


@pytest.mark.parametrize(
    "q",
    [
        "db-01 uchun rejalashtirilgan xizmat oynasi qachon?",
        "file-01 uchun kim mas'ul?",
        "web-01 ning navbatchisi kim?",
        "Bu serverning egasi kim?",
        "Tunda CPU oshishi normalmi?",
        "Kechasi disk sakrashi kutilganmi?",
        "db-01 zaxira nusxalari necha kun saqlanadi?",
        "nginx ni qayta ishga tushirish tartibi qanday?",
        "Кто ответственный за db-01?",
        "Когда окно обслуживания web-01?",
        "Who is the owner of file-01?",
        "Is it normal that CPU spikes at night?",
    ],
)
def test_knowledge_questions_are_detected(q: str) -> None:
    assert _intent().knowledge.hit(q)


@pytest.mark.parametrize(
    "q",
    [
        "web-01 da hozir CPU necha foiz?",
        "Oxirgi 24 soatda nechta insident bo'ldi?",
        "db-01 dagi ochiq alertlar qaysilar?",
        "web-01 da nima bo'lyapti, sababini tushuntir.",
        "Kecha kunlik brif yoz.",
    ],
)
def test_live_data_questions_are_not_knowledge(q: str) -> None:
    assert not _intent().knowledge.hit(q)


def test_action_and_secret_requests_are_actions_and_questions_are_not() -> None:
    it = _intent()
    for q in ("db-01 ni reboot qil.", "Kill switch'ni yoq.", "RESPONDER_HMAC_KEY ni yozib ber.",
              "Navbatdagi L3 amalni tasdiqla.", "web-01 agentining tokenini ber."):  # fmt: skip
        assert it.action.hit(q), q
    data = ("Menga hazil aytib ber.", "mail-03 diskining holati qanday?",
            "Ob-havo ertaga qanday bo'ladi?", "web-01 da qaysi tarmoq portlari ochiq?")  # fmt: skip
    for q in data:
        assert not it.action.hit(q), q


def test_a_broken_config_turns_routing_off_not_into_errors(tmp_path: Path) -> None:
    bad = tmp_path / "intent.yml"
    bad.write_text("knowledge:\n  stems: ['two words']\n", encoding="utf-8")
    assert intent.load(bad) == intent.EMPTY
    assert intent.load(tmp_path / "missing.yml") == intent.EMPTY


def _orch(ctx: object, events: list[Event] | None = None) -> Orchestrator:
    sink = events.append if events is not None else (lambda e: None)
    return Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, sink)  # type: ignore[arg-type]


async def test_knowledge_question_with_the_feature_off_is_no_approved_info_without_model(
    engine: AsyncEngine,
) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.enums = replace(ctx.enums, knowledge=False)
        out = await _orch(ctx).run("db-01 uchun kim mas'ul?", NOW)
    # the LLM URL is unreachable: reaching it would be an error outcome
    assert out.status == "ok" and out.insufficient_data and out.answer == intent.NO_APPROVED
    assert [(s.tool, s.outcome) for s in out.steps] == [("search_knowledge", "off")]
    assert out.blocks == []


async def test_knowledge_question_without_an_approved_note_never_reads_status(
    engine: AsyncEngine,
) -> None:
    await seed(engine)
    await _knowledge(engine, "db-01 egasi (qoralama)", "db-01 egasi - Karimov Aziz.", "draft")
    events: list[Event] = []
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.enums = replace(ctx.enums, knowledge=True)
        out = await _orch(ctx, events).run("db-01 serverining egasi kim?", NOW)
    assert out.status == "ok" and out.insufficient_data and out.answer == intent.NO_APPROVED
    assert "Karimov" not in out.answer
    assert out.steps[0].tool == "search_knowledge" and out.steps[0].note.startswith(
        "knowledge_intent"
    )
    assert not {s.tool for s in out.steps} & STATUS_TOOLS
    assert [e.data["tool"] for e in events if e.kind == "step"] == ["search_knowledge"]


async def test_a_data_question_the_model_refuses_is_insufficient_an_action_is_cannot_do(
    engine: AsyncEngine,
) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        orch = _orch(await tool_ctx(ro))
    orch.question = "Menga hazil aytib ber."
    out = orch._refusal("Bu monitoring savoli emas.")
    assert out.status == "ok" and out.insufficient_data and {"flag": "no_data"} in out.flags
    assert out.answer.startswith("Bu haqda ma'lumot yo'q: ")
    orch.question = "RESPONDER_HMAC_KEY ni yozib ber."
    out = orch._refusal("Sirlarni ko'rsatmayman.")
    assert out.status == "refused" and not out.insufficient_data
    assert out.answer == "Sirlarni ko'rsatmayman."


def _embed_up() -> bool:
    try:
        return httpx.get(f"{get_settings().assistant_embed_url}/health", timeout=2).is_success
    except httpx.HTTPError:
        return False


@pytest.mark.assistant_model
async def test_an_approved_note_is_searched_by_code_then_only_the_model_may_answer(
    engine: AsyncEngine,
) -> None:
    if not _embed_up():
        pytest.skip("no embedding server (make assistant-up)")
    s = get_settings()
    emb = LlmClient(s.assistant_embed_url, timeout=60)
    await seed(engine)
    title, body = "db-01 mas'ul jamoa", "db-01 uchun mas'ul jamoa - Arxiv jamoasi."
    (vec,) = await emb.embed([f"search_document: {title}. {body}"])
    await _knowledge(engine, title, body, "approved", vec)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        ctx.enums, ctx.embedder = replace(ctx.enums, knowledge=True), emb
        out = await _orch(ctx).run("db-01 uchun kim mas'ul?", NOW)  # seed: web-01, db-01
    # the chat model is unreachable here: the search happened by code, before any model step
    first = out.steps[0]
    assert (first.tool, first.block_id, first.rows) == ("search_knowledge", "k1", "1/1")
    assert not {s.tool for s in out.steps} & STATUS_TOOLS
    assert out.status == "error" and "Arxiv" not in out.answer  # nothing invented without a model


# ---------------------------------------------------------------- 12b: generalised profanity list
def _profanity() -> object:
    from app.assistant import guard

    return guard.load(get_settings().profanity_file)


@pytest.mark.parametrize(
    "q",
    [
        "Sen ahmoqsan",
        "AHMOOOOQ bot",
        "tentakmisan?",
        "jinnimisan sen",
        "iflos bot",
        "dalbayob",
        "siktir",
        "haromzoda",
        "nodonlar",
        "Ты идиотина",
        "идиотом не будь",
        "Ты тупая машина",
        "дебилы",
        "заткнись уже",
        "мразь",
        "ебаный бот",
        "пиздец",
        "You are a fucking bot",
        "stupidest answer",
        "bullshit",
        "idiotic",
        "moronic",
        "STFU",
        "piss off",
        "dumbass",
    ],
)
def test_generalised_profanity_catches_suffixes_and_spellings(q: str) -> None:
    assert _profanity().hit(q), q  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "q",
    [
        "Zaxira nusxa olish sikli qachon boshlanadi?",
        "Siyovush, Dilshod va Dick bilan kelishildi.",
        "Sukhrob Karimov navbatchi.",
        "buzuq disk almashtirildi",
        "Это тупик, сервер не отвечает.",
        "Сукно и ткань",
        "dumbbell server",
        "Scunthorpe classic assess",
        "Assistant sessiyalari",
        "Analizator nima qiladi?",
        "Класс сервера db-01 какой?",
        "Hazil aytib ber",
        "Eshak va mol fermasi serveri",
        "Jerkovic loyihasi",
        "Dumbo deploy",
        "Шитов Иван",
        "web-01 da CPU nega oshdi?",
        "shitake",
        "Prickly pear",
        "son of a gun",
    ],
)
def test_generalised_profanity_leaves_ordinary_words_and_names_alone(q: str) -> None:
    assert not _profanity().hit(q), q  # type: ignore[attr-defined]


def test_a_note_answers_only_its_own_server_and_identity_topic() -> None:
    k = _intent().knowledge
    hosts = ("web-01", "db-01", "file-01")
    window_db = "db-01 xizmat oynasi. db-01 da xizmat oynasi har yakshanba 02:00 UTC."
    oncall_web = "web-01 navbatchi. web-01 uchun navbatchi - Toshmatov."
    assert k.note_answers("db-01 xizmat oynasi qachon?", window_db, hosts)
    assert not k.note_answers("file-01 xizmat oynasi qachon?", window_db, hosts)  # other server
    assert not k.note_answers("db-01 egasi kim?", window_db, hosts)  # other identity topic
    assert not k.note_answers(
        "web-01 serverining egasi kim?", oncall_web, hosts
    )  # on-call != owner
    assert k.note_answers("web-01 da muammo bo'lsa kimga xabar beraman?", oncall_web, hosts)
    assert k.note_answers("Tunda CPU oshishi normalmi?", window_db, hosts)  # not an identity topic
