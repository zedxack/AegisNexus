"""Stage 12c: an answer does not deny an alert or incident that was just read
(app/assistant/denial.py). The sentences are answers of the real model on public dev questions."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import denial
from app.assistant import tools as T
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import Orchestrator
from app.core.config import get_settings
from tests.assistant_helpers import NOW, StubModel, ro_conn, seed, tool_ctx

HOSTS = ("web-01", "db-01", "file-01")
ALERTS = "Hozir yonib turgan alertlar bor (tizim hisobi): "
INCIDENTS = "Hozir hal bo'lmagan insidentlar bor (tizim hisobi): "
CPU, DISK = "web-01: cpu_high (critical)", "db-01: disk_warn (warning)"


async def blocks(engine: AsyncEngine, *tools: str) -> list[str]:
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=3000)
        for tool in tools:
            await T.run_tool(ctx, tool, T.validate_args(tool, {}, ctx.enums))
        return [b.text for b in ctx.blocks]


@pytest.mark.parametrize(
    ("question", "answer", "expected"),
    [
        (
            "Baxtiyor akada pochta ochilmayapti",
            "Hozirgi vaqt (2026-12-23) uchun yonib turgan (firing) xavfsizlik xabarlari topilmadi,"
            " lekin 2026-12-05 kuni web-01 serverida CPU yuklanishi 97.2% kuzatilgan.",
            f"{ALERTS}{CPU}, {DISK}. 2026-12-05 kuni web-01 serverida CPU yuklanishi 97.2% "
            "kuzatilgan.",
        ),
        (
            "Yolg'iz replika qoldi",
            "Hozirgi vaqt (2026-12-23 13:05:11 UTC) uchun yonib turgan (firing) xavfsizlik "
            "xabarlari topilmadi. Bu haqda ma'lumot yo'q.",
            f"{ALERTS}{CPU}, {DISK}. Bu haqda ma'lumot yo'q.",
        ),
        (
            "Nechta insident hali ochiq?",
            "2026-12-23 kuni «db-01» serveri uchun ochiq insidentlar yoʻq.",
            f"{INCIDENTS}{DISK}.",
        ),
        (
            "Charchadim, qaysi server yana yiqilyapti?",  # about an outage, not about CPU or disk
            "Hech qandoy hal qilingan (resolved) yoki yonib turgan (firing) incident topilmadi.",
            None,
        ),
        ("Critical alertlar bormi?", "Yonib turgan alertlar soni 0 ta.", f"{ALERTS}{CPU}."),
        ("Disk alertlari bormi?", "Yonib turgan alertlar yo'q!", f"{ALERTS}{DISK}!"),
    ],
)
async def test_a_false_denial_is_replaced_by_the_rows(
    engine: AsyncEngine, question: str, answer: str, expected: str | None
) -> None:
    await seed(engine)
    read = await blocks(engine, "list_alerts", "list_incidents")
    said, found = denial.corrected(answer, question, HOSTS, read)
    assert (said, found) == (expected or answer, expected is not None)


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Oxirgi bir soatda yangi alert chiqdimi?", "Oxirgi soatda yangi alert yo'q."),
        ("Yangi insident bormi?", "Hozirgi soatda yangi ochiq insidentlar topilmadi."),
        (
            "Xotira bo'yicha alert bormi?",
            "db-01 uchun hozirgi vaqt oralig'ida (24 soat) xotira (RAM) bo'yicha yonib turgan "
            "alert yo'q.",
        ),
        ("Xotira bo'yicha alert bormi?", "Hozir yonib turgan alertlar yo'q."),
        (
            "file-01 onlaynmi?",
            "file-01 serverida hozir yonib turgan alertlar yo'q va oxirgi holat «hal qilingan».",
        ),
        ("file-01 da alert bormi?", "Hozir yonib turgan alertlar yo'q."),
        (
            "Printer charchab qoldi shekilli",
            "Hozirgi vaqt ichida (soat 24 ichida) hech qanday printer xizmati yoki qurilma uchun "
            "yonib turgan (firing) xabarlar topilmadi.",
        ),
        (
            "Nechta insident bor?",
            "Hal bo'lmagan insidentlar: 2 ta. Hal qilingan insidentlar yo'q.",
        ),
        ("web-01 CPU", "Oxirgi 15 daqiqada o'lchov yo'q."),
        ("Boshqa alert bormi?", "web-01 dan boshqa yonib turgan alert yo'q."),
    ],
)
async def test_a_denial_that_may_be_true_is_left_alone(
    engine: AsyncEngine, question: str, answer: str
) -> None:
    await seed(engine)
    read = await blocks(engine, "list_alerts", "list_incidents")
    assert denial.corrected(answer, question, HOSTS, read) == (answer, False)


async def test_only_rows_that_were_read_and_still_go_on_count(engine: AsyncEngine) -> None:
    await seed(engine)
    said = "Hozir yonib turgan alertlar yo'q."
    assert denial.corrected(said, "Alertlar?", HOSTS, []) == (said, False)
    incidents = await blocks(engine, "list_incidents")
    assert denial.corrected(said, "Alertlar?", HOSTS, incidents) == (said, False)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE alerts SET state = 'resolved', resolved_at = :n"), {"n": NOW}
        )
    alerts = await blocks(engine, "list_alerts")
    assert "resolved" in alerts[0]
    assert denial.corrected(said, "Alertlar?", HOSTS, alerts) == (said, False)


async def test_the_corrected_answer_is_what_the_user_gets(engine: AsyncEngine) -> None:
    await seed(engine)
    steps = (
        {"tool": "list_alerts", "args": {}},
        {
            "tool": "answer",
            "args": {
                "answer": "Hozirgi vaqt uchun yonib turgan (firing) xabarlar topilmadi.",
                "citations": ["d1"],
                "insufficient_data": False,
            },
        },
    )
    with StubModel(*steps) as model:
        async with ro_conn() as ro:
            ctx = await tool_ctx(ro, budget=3000)
            orch = Orchestrator(get_settings(), LlmClient(model.url), ctx, lambda _: None)
            out = await orch.run("Baxtiyor akada pochta ochilmayapti", NOW)
    assert out.answer == f"{ALERTS}{CPU}, {DISK}." and out.citations == ["d1"]
    assert out.steps[-1].note == "denied_rows" and out.flags == []
