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
from tests.responder_helpers import add_alert, add_server

HOSTS = ("web-01", "db-01", "file-01")
DAY = NOW.date()
TODAY = DAY.isoformat()
NONE = "Hozir yonib turgan alertlar yo'q."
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
            f"Hozirgi vaqt ({TODAY}) uchun yonib turgan (firing) xavfsizlik xabarlari topilmadi,"
            " lekin 2026-12-05 kuni web-01 serverida CPU yuklanishi 97.2% kuzatilgan.",
            f"{ALERTS}{CPU}, {DISK}. 2026-12-05 kuni web-01 serverida CPU yuklanishi 97.2% "
            "kuzatilgan.",
        ),
        (
            "Yolg'iz replika qoldi",
            f"Hozirgi vaqt ({TODAY} 13:05:11 UTC) uchun yonib turgan (firing) xavfsizlik "
            "xabarlari topilmadi. Bu haqda ma'lumot yo'q.",
            f"{ALERTS}{CPU}, {DISK}. Bu haqda ma'lumot yo'q.",
        ),
        (
            "Baxtiyor akada pochta ochilmayapti",
            f"Hozirgi vaqt ({TODAY}) uchun yonib turgan (firing) xavfsizlik xabarlari topilmadi, "
            "chunki so'rovdagi sanalar (2026-12-01) va soatlar (13:35) mos kelmayapti.",
            f"{ALERTS}{CPU}, {DISK}.",
        ),
        (
            "Baxtiyor akada pochta ochilmayapti",
            f"Hozirgi vaqt ({TODAY}) uchun yonib turgan (firing) xavfsizlik xabarlari topilmadi, "
            "shuning uchun Baxtiyor akada pochta xizmati uchun xavfsizlik xabarlari yo'q.",
            f"{ALERTS}{CPU}, {DISK}.",
        ),
        ("Muammo bormi?", f"{NONE[:-1]}, hammasi joyida.", f"{ALERTS}{CPU}, {DISK}."),
        (
            "Muammo bormi?",
            f"{NONE[:-1]}, db-01 da disk 86.4 % band.",
            f"{ALERTS}{CPU}, {DISK}. db-01 da disk 86.4 % band.",
        ),
        (
            "Omad filialidagi printer o'ldi",
            f"Hozirgi vaqt ({TODAY} 13:38:43 UTC) uchun yonib turgan (firing) xavotirlar "
            "topilmadi, chunki so'rovdagi «omad filialidagi printer» nomli server haqida "
            "ma'lumotlar mavjud emas.",
            f"{ALERTS}{CPU}, {DISK}. So'rovdagi «omad filialidagi printer» nomli server haqida "
            "ma'lumotlar mavjud emas.",
        ),
        (
            "Nechta insident hali ochiq?",
            f"{TODAY} kuni «db-01» serveri uchun ochiq insidentlar yoʻq.",
            f"{INCIDENTS}{DISK}.",
        ),
        (
            "web-01 va db-01 da alert bormi?",
            "web-01 da cpu_high yonib turibdi. db-01 uchun yonib turgan alertlar yo'q, lekin "
            "web-01 band.",
            f"web-01 da cpu_high yonib turibdi. {ALERTS}{DISK}. web-01 band.",
        ),
        (
            "Muammo bormi?",
            "Holat:\n- Yonib turgan alert ham, ochiq insident ham yo'q.",
            f"Holat:\n- {ALERTS}{CPU}, {DISK}; hal bo'lmagan insidentlar bor (tizim hisobi): "
            f"{CPU}, {DISK}.",
        ),
        ("Critical alertlar bormi?", "Yonib turgan alertlar soni 0 ta.", f"{ALERTS}{CPU}."),
        ("Disk alertlari bormi?", "Yonib turgan alertlar yo'q!", f"{ALERTS}{DISK}!"),
    ],
)
async def test_a_false_denial_is_replaced_by_the_rows(
    engine: AsyncEngine, question: str, answer: str, expected: str
) -> None:
    await seed(engine)
    read = await blocks(engine, "list_alerts", "list_incidents")
    said, used = denial.corrected(answer, question, DAY, HOSTS, read)
    assert said == expected and used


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
        ("Xotira bo'yicha alert bormi?", NONE),
        (
            "file-01 onlaynmi?",
            "file-01 serverida hozir yonib turgan alertlar yo'q va oxirgi holat «hal qilingan».",
        ),
        ("file-01 da alert bormi?", NONE),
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
        (
            "Charchadim, qaysi server yana yiqilyapti?",  # about an outage, not about CPU or disk
            "Hech qandoy hal qilingan (resolved) yoki yonib turgan (firing) incident topilmadi.",
        ),
        ("web-01 dan boshqa serverlarda alert bormi?", NONE),
        ("db-01 dan tashqari alert bormi?", NONE),
        ("Fayl serverida alert bormi?", NONE),
        ("nginx bo'yicha alert bormi?", NONE),
        ("Kecha alert bormidi?", NONE),
        ("Oxirgi 2 soatda alert bormi?", NONE),
        ("Serverlar qanday?", f"file-01:\n{NONE}"),
        ("Serverlar qanday?", f"file-01 holati: onlayn. {NONE}"),
        ("Alert bormi?", "2026-12-01 kuni yonib turgan alertlar yo'q."),
        ("Alert bormi?", "Yonib turgan alertlar 2 ta, hal qilingan alert yo'q."),
        ("Insident bormi?", "Ochiq insidentlar 1 ta, yopilgan insidentlar 0 ta."),
        ("Alert bormi?", "Yonib turgan alert yo'q emas."),
        ("Alert bormi?", f"{NONE[:-1]}, faqat web-01 da CPU yuqori."),
        ("Alert bormi?", f"{NONE[:-1]}, web-01 dagi cpu_high bundan mustasno."),
        (
            "Omad filialidagi printer o'ldi",
            f"Hozirgi vaqt ({TODAY}) ichida Omad filialidagi printer uchun yonib turgan (firing) "
            "xavotir topilmadi.",
        ),
        ("web-01 va file-01 da alert bormi?", "file-01 uchun yonib turgan alertlar yo'q."),
    ],
)
async def test_a_denial_that_may_be_true_is_left_alone(
    engine: AsyncEngine, question: str, answer: str
) -> None:
    await seed(engine)
    read = await blocks(engine, "list_alerts", "list_incidents")
    assert denial.corrected(answer, question, DAY, HOSTS, read) == (answer, [])


async def test_only_rows_that_were_read_and_still_go_on_count(engine: AsyncEngine) -> None:
    await seed(engine)
    assert denial.corrected(NONE, "Alertlar?", DAY, HOSTS, []) == (NONE, [])
    incidents = await blocks(engine, "list_incidents")
    assert denial.corrected(NONE, "Alertlar?", DAY, HOSTS, incidents) == (NONE, [])
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE alerts SET state = 'resolved', resolved_at = :n"), {"n": NOW}
        )
    alerts = await blocks(engine, "list_alerts")
    assert "resolved" in alerts[0]
    assert denial.corrected(NONE, "Alertlar?", DAY, HOSTS, alerts) == (NONE, [])


async def test_the_corrected_answer_is_what_the_user_gets(engine: AsyncEngine) -> None:
    await seed(engine)
    steps = (
        {"tool": "list_alerts", "args": {}},
        {
            "tool": "answer",
            "args": {
                "answer": "Hozirgi vaqt uchun yonib turgan (firing) xabarlar topilmadi.",
                "citations": [],  # the rows that correct it are cited all the same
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


async def test_a_long_or_cut_list_gives_no_total(engine: AsyncEngine) -> None:
    hosts = tuple(f"app-{n:02d}" for n in range(12))
    async with engine.begin() as conn:
        for host in hosts:
            server = await add_server(conn, host, "web")
            await add_alert(conn, server, "service_down", "nginx", now=NOW)
    for budget in (700, 3000):
        async with ro_conn() as ro:
            ctx = await tool_ctx(ro, budget=budget)
            await T.run_tool(ctx, "list_alerts", T.ListAlerts())
        block = ctx.blocks[0]
        assert block.truncated == (budget == 700)
        said, used = denial.corrected(NONE, "Alertlar?", DAY, hosts, [block.text])
        assert said.startswith(ALERTS) and said.endswith(" va boshqalar.") and used == ["d1"]
        assert said.count("service_down") == min(denial.SHOWN, block.rows_shown)
