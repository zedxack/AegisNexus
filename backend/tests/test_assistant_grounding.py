"""Stage 12c: list calls stay as wide as the question (app/assistant/grounding.py)."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import facts, grounding
from app.assistant import tools as T
from app.assistant.format import Block
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import CLARIFY_SERVER, Orchestrator
from app.core.config import get_settings
from tests.assistant_helpers import NOW, many_alerts, ro_conn, seed, tool_ctx

EVAL = Path(__file__).resolve().parents[2] / "docs/assistant/eval"
HOSTS = ("web-01", "db-01", "file-01")
ENUMS = T.Enums(
    HOSTS,
    ("cpu.percent", "mem.percent"),
    ("cleanup_old_logs", "kill_mem_hog", "restart_failed_service"),
    (),
    ("cpu_high", "mem_high", "disk_warn", "disk_crit", "service_down", "server_offline"),
)


DAY = date(2026, 12, 22)
TODAY = {"from_date": "2026-12-22", "to_date": "2026-12-22"}
AUTUMN = {"from_date": "2026-11-01", "to_date": "2026-11-30"}


def widened(tool: str, args: dict[str, object], question: str) -> tuple[dict[str, object], str]:
    out, dropped = grounding.widen(tool, T.validate_args(tool, args, ENUMS), question, DAY)
    return out.model_dump(mode="json", exclude_none=True), ",".join(dropped)


@pytest.mark.parametrize(
    ("tool", "args", "question", "expected", "dropped"),
    [
        # seen live: the model added all three by itself and answered "0"
        ("list_alerts", {**TODAY, "severity": "critical", "rule_key": "cpu_high"},
         "Unda hozir nechta alert bor?", {}, "from_date,rule_key,severity,to_date"),
        ("list_incidents", {**TODAY, "status": "open"}, "Men uchun ochiq insidentlarni sana",
         {"status": "open"}, "from_date,to_date"),
        ("list_alerts", {"since_hours": 1}, "Alertlar bormi?", {}, "since_hours"),
        ("list_alerts", {"since_hours": 72}, "Alertlar bormi?", {"since_hours": 72}, ""),
        ("list_actions", TODAY, "Qanday amallar bajarilgan?", {}, "from_date,to_date"),
        # the question names it
        ("list_alerts", TODAY, "Bugun nechta alert bo'ldi?", TODAY, ""),
        ("list_alerts", {"since_hours": 3}, "So‘nggi 3 soatdagi alertlar", {"since_hours": 3}, ""),
        ("list_alerts", {"severity": "critical"}, "Kritik alertlar bormi?",
         {"severity": "critical"}, ""),
        ("list_alerts", {"rule_key": "mem_high"}, "RAM bo'yicha alert bormi?",
         {"rule_key": "mem_high"}, ""),
        ("list_alerts", {"rule_key": "service_down"}, "Qaysi xizmatlar to'xtagan?",
         {"rule_key": "service_down"}, ""),
        # "necha marta" is not the month, "kechikish" not yesterday
        ("list_alerts", TODAY, "Alert necha marta chiqqan, kechikish bormi?", {},
         "from_date,to_date"),
        # only a period the default window covers is dropped, so no row is lost by a missed word
        ("list_alerts", AUTUMN, "Kuzda qanday alertlar bo'lgan?", AUTUMN, ""),
        # the latest incident without a period can be older than the default week
        ("list_incidents", TODAY, "Oxirgi insident qaysi serverda bo'lgan?",
         {"since_hours": 720}, "from_date,to_date"),
        ("list_incidents", {"since_hours": 168}, "Oxirgi insident qaysi serverda bo'lgan?",
         {"since_hours": 720}, "since_hours"),
        ("list_incidents", {"since_hours": 168}, "Hal bo'lmagan insidentlarni sanab bering", {},
         "since_hours"),
        ("list_incidents", {"since_hours": 24}, "Oxirgi 24 soatdagi insidentlar",
         {"since_hours": 24}, ""),
        ("get_server_status", {"hostname": "db-01"}, "Holat?", {"hostname": "db-01"}, ""),
    ],
)  # fmt: skip
def test_only_filters_the_question_gives_a_reason_for_stay(
    tool: str,
    args: dict[str, object],
    question: str,
    expected: dict[str, object],
    dropped: str,
) -> None:
    assert widened(tool, args, question) == (expected, dropped)


@pytest.mark.parametrize(
    "question",
    [
        "Alerts from last night?", "What happened this morning?", "Any alerts on Monday?",
        "Alerts in December?", "Alerts in the past 2 hrs", "Alerts in the last 15 mins",
        "Oxirgi 30 min ichidagi alertlar", "Sentyabrda nechta alert bo'lgan?",
        "Oktyabrdagi alertlar", "O'tgan oydan beri alertlar", "Tushdan beri alert bormi?",
        "Shu hafta nechta insident ochildi?", "Алерты за последние сутки", "Алерты в декабре",
        "Алерты за ночь", "В понедельник были алерты?",
    ],
)  # fmt: skip
def test_a_named_period_is_kept(question: str) -> None:
    assert grounding.names_period(question)
    assert widened("list_alerts", TODAY, question) == (TODAY, "")


@pytest.mark.parametrize(
    "question",
    [
        "Hozir nechta alert bor?", "Insidentlarni sana", "Alert necha marta chiqqan?",
        "Hozirgi kunda muammo bormi?", "Oyna ochilmayapti", "Mayli, alertlarni ko'rsat",
        "Kechikish bormi?", "Какие алерты сейчас?", "Which alerts are firing?",
    ],
)  # fmt: skip
def test_ordinary_words_are_not_a_period(question: str) -> None:
    assert not grounding.names_period(question)


@pytest.mark.parametrize(
    ("field", "value", "question", "kept"),
    [
        ("severity", "critical", "Any urgent alerts?", True),
        ("severity", "critical", "Есть серьёзные алерты?", True),
        ("severity", "critical", "Shoshilinch ogohlantirishlar bormi?", True),
        ("severity", "critical", "Ogohlantirishlar bormi?", False),
        ("severity", "warning", "warn alertlar nechta?", True),
        ("severity", "warning", "Ogohlantirishlar bormi?", False),
        ("rule_key", "cpu_high", "Any processor alerts?", True),
        ("rule_key", "disk_warn", "Joy tugayapti degan alert bormi?", True),
        ("rule_key", "disk_warn", "Hammasi joyidami, alert yo'qmi?", False),
        ("rule_key", "mem_high", "RAMda alert bormi?", True),
        ("rule_key", "server_offline", "Aloqa uzilgan alertlar bormi?", True),
        ("rule_key", "server_offline", "Serverda qanday alertlar bor?", False),
        ("rule_key", "mem_high", "Telegramga kelgan alertlar qaysilar?", False),
    ],
)
def test_severity_and_subject_words(field: str, value: str, question: str, kept: bool) -> None:
    assert (field in widened("list_alerts", {field: value}, question)[0]) is kept


def test_expected_arguments_of_the_public_dev_sets_are_kept() -> None:
    checked = 0
    for split in ("dev", "dev2"):
        for line in (EVAL / split / "items.jsonl").read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            truth = item["truth"] or {}
            if truth.get("tool") in grounding.DEFAULT_HOURS:
                args = T.validate_args(truth["tool"], truth["args"], ENUMS)
                assert grounding.widen(truth["tool"], args, item["question"], DAY) == (args, {})
                checked += 1
    assert checked == 12


async def test_a_call_inside_a_complete_result_is_known(engine: AsyncEngine) -> None:
    seeded = await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=2000)

        async def read(**args: object) -> tuple[str, T.ToolArgs, Block]:
            parsed = T.validate_args("list_alerts", args, ctx.enums)
            block = (await T.run_tool(ctx, "list_alerts", parsed)).block
            assert block is not None
            return "list_alerts", parsed, block

        def inside(tool: str, reads: list[tuple[str, T.ToolArgs, Block]], **args: object) -> object:
            return grounding.contained(tool, T.validate_args(tool, args, ctx.enums), reads)

        whole = [await read()]
        assert whole[0][2].rows_total == 2
        assert inside("list_alerts", whole, hostname="db-01", severity="critical") == "d1"
        assert inside("list_alerts", whole) == "d1"
        assert inside("list_alerts", whole, since_hours=48) is None  # another period
        assert inside("list_incidents", whole) is None
        firing = [await read(state="firing", hostname="db-01")]
        assert inside("list_alerts", firing) is None  # wider than what was read
        assert inside("list_alerts", firing, state="resolved", hostname="db-01") is None

        await many_alerts(engine, seeded.web, 40)
        cut = [await read()]
        assert cut[0][2].truncated and inside("list_alerts", cut, state="firing") is None


@pytest.mark.parametrize(
    ("question", "more"),
    [
        ("Explain the latest incident", True),
        ("Какая причина последнего инцидента?", True),
        ("Oxirgi insident tafsilotlarini ayting", True),
        ("Oxirgi insidentda nima bo'lgan?", True),
        ("Hozir nechta alert bor?", False),
    ],
)
def test_only_a_cause_or_details_need_more_than_a_list(question: str, more: bool) -> None:
    assert grounding.needs_details(question) is more


async def test_orchestrator_applies_the_question_to_a_model_call(engine: AsyncEngine) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)
        orch.question = "Unda hozir nechta alert bor?"
        asked = {"hostname": "db-01", "state": "firing", "severity": "critical",
                 "from_date": NOW.date().isoformat()}  # fmt: skip
        parsed = T.validate_args("list_alerts", asked, ctx.enums)
        call, note, hint = orch._ground("list_alerts", parsed, [], inferred=False)
        assert call.model_dump(exclude_none=True) == {"state": "firing"}
        assert note == (
            "host_not_in_question; not_in_question: from_date=2026-12-05, severity=critical"
        )
        assert "severity=critical" in hint
        wide = T.validate_args("list_alerts", {}, ctx.enums)
        assert orch._ground("list_alerts", wide, [], inferred=False) == (wide, "", "")

        orch.question = "Swap qancha band?"
        assert orch._server_missing("get_metric_summary", [])
        assert not orch._server_missing("get_metric_summary", ["web-01"])
        await T.run_tool(ctx, "list_alerts", wide)  # a server can come from what was read
        assert not orch._server_missing("get_metric_summary", [])


async def test_unresolved_incident_is_listed_whatever_its_age(engine: AsyncEngine) -> None:
    seeded = await seed(engine)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE incidents SET detected_at = detected_at - interval '9 days'")
        )
        await conn.execute(
            text("UPDATE incidents SET status = 'resolved' WHERE id = :i"),
            {"i": seeded.incident_db},
        )
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=2000)

        async def total(**args: object) -> int:
            parsed = T.validate_args("list_incidents", args, ctx.enums)
            block = (await T.run_tool(ctx, "list_incidents", parsed)).block
            assert block is not None
            return block.rows_total

        ctx.question = "Oxirgi insidentlar qaysilar?"
        assert await total() == 1  # the open one; the resolved one is outside the week
        assert "shu davrdan eski bo'lsa ham" in ctx.blocks[-1].text
        assert await total(status="open") == 1
        assert await total(since_hours=24) == 1
        ctx.question = "Oxirgi 7 kunda nechta insident ochildi?"
        assert await total() == 0  # the question names a period: only what began in it
        assert await total(from_date="2026-12-05") == 0


@pytest.mark.parametrize(
    ("tool", "question", "missing"),
    [
        ("get_metric_summary", "Menga swap qancha ekanini ayting", True),
        ("get_metric_summary", "Qaysi serverda CPU eng yuqori?", False),
        ("get_metric_summary", "Baza protsessori qancha band?", False),
        ("get_metric_summary", "Nega alertlar ko'paydi?", False),
        ("get_server_status", "Server holati qanday?", True),
        ("get_server_status", "Serverlar holati qanday?", False),
        ("get_server_status", "Saytimiz sekinlashdi", False),
        ("get_server_status", "Is any server down?", False),
        ("get_server_status", "Nechta server onlayn?", False),
        ("get_server_status", "Onlayn server bormi?", False),
        ("get_server_status", "Is the server up?", True),
        ("get_metric_summary", "Qayerda CPU ko'p ishlatilyapti?", False),
        ("get_metric_summary", "Kimda disk to'lib qolyapti?", False),
        ("get_metric_summary", "Где самая высокая загрузка CPU?", False),
        ("list_alerts", "Server alertlari", False),
    ],
)
def test_a_metric_of_an_unnamed_server_needs_the_server(
    tool: str, question: str, missing: bool
) -> None:
    assert grounding.server_missing(tool, question) is missing


@pytest.mark.parametrize(
    ("question", "status"),
    [
        ("Serverlar yaxshimi?", True),
        ("Tizimda hammasi joyidami?", True),
        ("Nima muammo bor, bilasanmi?", True),
        ("Hozirgi holat qanday?", True),
        ("Infratuzilmaning umumiy holati qanday?", True),
        ("What is the current status?", True),
        ("Всё работает?", True),
        ("Holati qanday?", False),  # of what?
        ("web-01 holati qanday?", False),
        ("Printerda muammo bormi?", False),
        ("Kecha serverlarda muammo bormidi?", False),
        ("Serverlar yaxshimi, bo'lmasa qayta yukla", False),
    ],
)
def test_status_overview_needs_the_whole_question(question: str, status: bool) -> None:
    spec = facts.detect(question, HOSTS, NOW)
    assert (spec is not None and spec.kind == "status") is status


async def test_quiet_status_overview(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE alerts SET state = 'resolved', resolved_at = :t"), {"t": NOW}
        )
        await conn.execute(text("UPDATE incidents SET status = 'resolved'"))
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, now=NOW + timedelta(minutes=5))
        # the model's address is a closed port: the answer comes from code
        orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)
        out = await orch.run("Salom, serverlar yaxshimi?", NOW)
    assert out.status == "ok" and out.citations == ["d1"]
    assert out.answer.splitlines() == [
        "Hozirgi holat: 2 ta faol serverdan 2 tasi onlayn.",
        "- yonib turgan alertlar: 0 ta",
        "- hal bo'lmagan insidentlar: 0 ta",
    ]
    assert [(s.tool, s.args) for s in out.steps] == [("get_server_status", {"overview": True})]
    assert CLARIFY_SERVER not in out.answer
