"""Stage 12c: list calls stay as wide as the question (app/assistant/grounding.py)."""

import json
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.assistant import facts, grounding, postcheck
from app.assistant import tools as T
from app.assistant.format import Block
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import CLARIFY_SERVER, Orchestrator, Outcome
from app.core.config import get_settings
from tests.assistant_helpers import NOW, StubModel, many_alerts, ro_conn, seed, tool_ctx
from tests.responder_helpers import add_alert, add_server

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
        # a state nobody asked for hides the newest incident (live-dev LD22)
        ("list_incidents", {"status": "resolved", "since_hours": 720},
         "Oxirgi insident qaysi serverda bo'lgan?", {"since_hours": 720}, "status"),
        ("list_incidents", {"status": "open"}, "Oxirgi insident qaysi serverda bo'lgan?",
         {"since_hours": 720}, "status"),
        ("list_incidents", {"status": "resolved"}, "Hal bo'lmagan insidentlar bormi?", {},
         "status"),
        ("list_incidents", {"status": "resolved"}, "Hal bo'lgan insidentlar bormi?",
         {"status": "resolved"}, ""),
        ("list_incidents", {"status": "open"}, "Oxirgi ochiq insident qaysi?",
         {"status": "open", "since_hours": 720}, ""),
        ("list_alerts", {"state": "firing"}, "Alertlar bormi?", {"state": "firing"}, ""),
        # "now" is the last quarter of an hour, not one minute
        ("get_metric_summary",
         {"hostname": "web-01", "metric": "cpu.percent", "window_minutes": 1},
         "web-01 CPU necha foiz?",
         {"hostname": "web-01", "metric": "cpu.percent", "window_minutes": 15}, ""),
        ("get_metric_summary",
         {"hostname": "web-01", "metric": "cpu.percent", "window_minutes": 5},
         "web-01 da oxirgi 5 daqiqada CPU qancha?",
         {"hostname": "web-01", "metric": "cpu.percent", "window_minutes": 5}, ""),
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
        # review of PR #69: these were dropped, and "last 2h" became 24 h
        "Alerts in the last 2h", "last 30m alerts", "Alerts from the past 1d", "Alerts overnight",
        "Alerts after 3pm", "Alerts on Dec 5", "14:00 dan keyin alert bormi?",
        "Tundan beri alertlar", "Yarim tundan keyin alert bormi", "Peshindan beri nechta alert?",
        "Saharda alert bo'ldimi?", "Kechki alertlar", "Kechagacha nechta alert bor edi?",
        "Bir sutka ichida nechta alert?", "Oxirgi reboot'dan beri alertlar",
        "Алерты позавчера", "Алерты за полчаса", "Алерты за 2 ч", "Алерты за 15 мин",
        "Xayrli kun, bugun nechta alert bor?", "Good morning, any alerts last night?",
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
        # a greeting is not a period, or the invented "today" would stay
        "Xayrli kun, hozir nechta alert bor?", "Xayrli tong! Alertlar bormi?",
        "Good morning, any alerts firing?", "Добрый день, какие алерты?",
        "Yangi yilingiz bilan! Ochiq insidentlar bormi?", "Kundalik ishlar: alertlarni ko'rsat",
        "Disk 90 foizga tushganmi?", "CPU 95 % dan oshgan alertlar",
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
        ("rule_key", "mem_high", "RAMdan alert keldimi?", True),
        ("rule_key", "mem_high", "RAMdagi alertlar", True),
        ("rule_key", "mem_high", "Алерты по ОЗУ", True),
        ("rule_key", "cpu_high", "Алерты по ЦП", True),
        ("rule_key", "server_offline", "How many server down alerts?", True),
        ("rule_key", "server_offline", "Offlayn bo'lgan serverlar alertlari", True),
        ("rule_key", "server_offline", "Недоступные серверы: алерты", True),
        ("rule_key", "service_down", "nginx to'xtagani haqida alert bormi?", True),
        ("severity", "critical", "Опасные алерты", True),
        ("severity", "critical", "high priority alerts", True),
        ("severity", "critical", "Avariya darajasidagi alertlar", True),
        ("severity", "warning", "non-critical alerts", True),
        ("severity", "warning", "Kritik bo'lmagan alertlar", True),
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
        assert inside("list_alerts", whole, hostname="db-01", state="firing") == "d1"
        # a severity that survived `widen` is the question's: its exact count is worth a read
        assert inside("list_alerts", whole, severity="critical") is None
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
        assert "(from_date, severity)" in hint and "critical" not in hint
        orch.question = "Oxirgi insident qaysi serverda?"
        asked = {"since_hours": 168}
        parsed = T.validate_args("list_incidents", asked, ctx.enums)
        call, note, hint = orch._ground("list_incidents", parsed, [], inferred=False)
        assert call.model_dump(exclude_none=True) == {"since_hours": 720}
        assert note == "not_in_question: since_hours=168; latest: since_hours=720"
        assert "30 kun" in hint
        wide = T.validate_args("list_incidents", {}, ctx.enums)
        assert orch._ground("list_incidents", wide, [], inferred=False)[1:] == (
            "latest: since_hours=720",
            "\nEslatma: eng oxirgisini topish uchun 30 kun o'qildi.",
        )

        orch.question = "Unda hozir nechta alert bor?"
        wide = T.validate_args("list_alerts", {}, ctx.enums)
        assert orch._ground("list_alerts", wide, [], inferred=False) == (wide, "", "")

        orch.question = "Swap qancha band?"
        assert orch._server_missing("get_metric_summary", [])
        assert not orch._server_missing("get_metric_summary", ["web-01"])
        await T.run_tool(ctx, "list_alerts", wide)  # a server can come from what was read
        assert not orch._server_missing("get_metric_summary", [])


FINALS = {"answer"}
SAID = {
    "tool": "answer",
    "args": {"answer": "2 ta alert bor.", "citations": ["d1"], "insufficient_data": False},
}


def call(tool: str, **args: object) -> dict[str, object]:
    return {"tool": tool, "args": args}


async def answered(
    engine: AsyncEngine, question: str, *steps: dict[str, object] | str
) -> tuple[Outcome, StubModel]:
    await seed(engine)
    with StubModel(*steps) as model:
        async with ro_conn() as ro:
            ctx = await tool_ctx(ro, budget=3000)
            orch = Orchestrator(get_settings(), LlmClient(model.url), ctx, lambda _: None)
            return await orch.run(question, NOW), model


async def test_a_call_inside_what_was_read_ends_the_reading(engine: AsyncEngine) -> None:
    out, model = await answered(
        engine,
        "Hozir nechta alert bor, nima qilish kerak?",
        call("list_alerts", hostname="db-01", severity="critical"),
        call("list_alerts", hostname="db-01", state="firing"),
        SAID,
    )
    assert [(s.tool, s.args, s.outcome) for s in out.steps[:2]] == [
        ("list_alerts", {}, "ok"),
        ("list_alerts", {"hostname": "db-01", "state": "firing"}, "duplicate"),
    ]
    assert "savolda yo'q filtr olib tashlandi (severity)" in model.told(1)
    # the model sees the call that ran: it repeated a dropped "critical" in its answer
    ran = [m["content"] for m in model.requests[1]["messages"] if m["role"] == "assistant"]
    assert [json.loads(c) for c in ran] == [{"tool": "list_alerts", "args": {}}]
    assert out.steps[1].note == "contained_in d1" and "Endi javob bering." in model.told(2)
    assert "list_alerts" in model.tools(1) and model.tools(2) == FINALS
    assert out.status == "ok" and out.answer.startswith("2 ta alert bor.")


@pytest.mark.parametrize(
    ("question", "step", "longest"),
    [
        ("Unda hozir nechta alert bor?", call("list_alerts", state="firing"), 220),
        ("Hal bo'lmagan insidentlarni sanab bering", call("list_incidents", status="open"), 420),
        ("Alertlarni web-01 bo'yicha ko'rsat", call("list_alerts", hostname="web-01"), 420),
    ],
)
async def test_the_answer_follows_the_list_that_was_asked_for(
    engine: AsyncEngine, question: str, step: dict[str, object], longest: int
) -> None:
    out, model = await answered(engine, question, step, SAID)
    assert [(s.tool, s.outcome) for s in out.steps] == [(step["tool"], "ok"), ("answer", "final")]
    assert model.tools(1) == FINALS and "Sabab yoki taxmin qo'shmang" in model.told(1)
    schema = model.requests[1]["response_format"]["json_schema"]["schema"]["anyOf"][0]
    assert f"{{0,{longest}}}" in schema["properties"]["args"]["properties"]["answer"]["pattern"]


async def resolved_incident(
    conn: AsyncConnection,
    server: UUID,
    began: datetime,
    rule: str = "service_down",
    metric: str = "service.up",
) -> None:
    """An incident of one alert that lasted seven minutes."""
    alert, incident = await add_alert(conn, server, rule, "x", now=began, state="resolved")
    ended = {"r": began + timedelta(minutes=7), "a": alert, "i": incident, "m": metric}
    await conn.execute(text("UPDATE alerts SET resolved_at = :r, metric = :m WHERE id = :a"), ended)
    await conn.execute(
        text("UPDATE incidents SET status = 'resolved', resolved_at = :r WHERE id = :i"), ended
    )


async def from_code(question: str, now: datetime = NOW) -> tuple[list[str], str]:
    """(lines, tool) of an answer that needs no model: its address is a closed port."""
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, now=now)
        llm = LlmClient("http://127.0.0.1:9")
        out = await Orchestrator(get_settings(), llm, ctx, lambda _: None).run(question, now)
    assert out.status == "ok" and out.citations == ["d1"] and out.metrics["model_steps"] == 0
    assert all(i in out.blocks[0].text for i in re.findall(r"\bi[0-9a-f]{6}\b", out.answer))
    return out.answer.splitlines(), out.steps[0].tool


async def test_why_one_server_is_in_trouble(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        server = await add_server(conn, "file-01", "file", status="offline")
        await resolved_incident(conn, server, NOW - timedelta(days=2))
        await resolved_incident(conn, server, NOW - timedelta(days=9), "swap_high", "swap.percent")
        await resolved_incident(conn, server, NOW - timedelta(hours=9), "mem_high", "mem.percent")
        await resolved_incident(
            conn, server, NOW - timedelta(hours=5), "disk_warn", "disk.used_percent"
        )
        await add_server(conn, "app-01", "web")
        odd = await add_server(conn, "app-02", "web")
        alert, _ = await add_alert(conn, odd, "ml_anomaly", "", now=NOW)
        await conn.execute(
            text("UPDATE alerts SET metric = 'ml.anomaly_score' WHERE id = :a"), {"a": alert}
        )
    now = NOW + timedelta(minutes=5)
    web, tool = await from_code("Salom, web-01 nega javob bermayapti?", now)
    assert tool == "get_server_status" and web[1].startswith("- holat: online")
    assert web[2] == "- yonib turgan alertlar: cpu_high (critical, 97.2%, chegara 90%)"
    assert "CPU 95 %" in web[3] and web[4] == "- hal bo'lmagan insidentlar: 1 ta"
    assert web[5:] == [
        "web-01 hozir onlayn: signal kelib turibdi.",  # the question says that it is not
        "Hozir ko'rinayotgan muammo: protsessor yuklanishi yuqori.",
    ]
    slow, _ = await from_code("web-01 nega sekin?", now)
    assert slow[5:] == ["Ehtimoliy sabab: protsessor yuklanishi yuqori."]
    disk, _ = await from_code("Why is db-01 slow?", now)
    assert "disk_warn (warning, 86.4%, /var, chegara 85%)" in disk[2]
    assert disk[3].endswith("yo'q") and disk[5].startswith("Aniq sabab tasdiqlanmadi")
    away, _ = await from_code("file-01 nega ishlamayapti?", now)
    assert away[1] == "- holat: offline" and "signal kelmayapti" in away[-1]
    # the outage first, although other incidents were resolved after it; one is older than a week
    assert "so'nggi 7 kunda" in away[5]
    assert re.fullmatch(r"  service_down \(i[0-9a-f]{6}\): .* davomiyligi 7m00s", away[6])
    assert [line.split()[0] for line in away[6:-1]] == ["service_down", "disk_warn", "mem_high"]
    fine, _ = await from_code("Nega app-01 sekin?", now)
    assert fine[5] == "Aniq sabab ko'rinmayapti: bu serverda yonib turgan alert yo'q."
    unclear, _ = await from_code("Nega app-02 sekin?", now)  # an alert that explains nothing
    assert "ml_anomaly" in unclear[2] and unclear[5].startswith("Aniq sabab tasdiqlanmadi")


@pytest.mark.parametrize(
    ("question", "host"),
    [
        ("web-01 nega sekin ishlayapti?", "web-01"),
        ("Почему web-01 тормозит?", "web-01"),
        ("web-01 nima uchun kerak?", None),
        ("web-01 kecha nega sekin edi?", None),
        ("web-01 nega sekin, tuzatib ber", None),
        ("web-01 nega sekin va diski qancha?", None),
        ("web-01 va db-01 nega sekin?", None),
        ("web-01 da nega alertlar ko'p?", None),
        ("Nega sekin?", None),
    ],
)
def test_only_the_trouble_of_one_server(question: str, host: str | None) -> None:
    spec = facts.detect(question, HOSTS, NOW)
    assert (spec.host if spec and spec.kind == "cause" else None) == host


async def test_the_latest_incident_and_alert_by_code(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        server = await add_server(conn, "file-01", "file")
        await resolved_incident(conn, server, NOW + timedelta(minutes=1))
    now = NOW + timedelta(minutes=30)
    last, tool = await from_code("Oxirgi insident qaysi serverda bo'lgan?", now)
    assert tool == "list_incidents" and last[0].startswith("Eng oxirgi insident: file-01 serverida")
    assert "resolved" in last[3] and "davomiyligi 7m00s" in last[3]
    still, _ = await from_code("What was the last open incident?", now)
    assert "file-01" not in still[0] and "hali hal bo'lmagan" in still[3]
    critical, tool = await from_code("Eng oxirgi critical alert qaysi serverda chiqqan?", now)
    assert tool == "list_alerts" and "critical alert: " in critical[0]
    warning, _ = await from_code("Oxirgi warning alert qaysi?", now)
    assert "db-01 serverida" in warning[0] and "disk_warn (warning, 86.4%" in warning[1]
    none, _ = await from_code("web-01 dagi oxirgi hal qilingan insident qaysi?", now)
    assert none == ["web-01 dagi hal qilingan insident bazada topilmadi."]


@pytest.mark.parametrize(
    "question",
    [
        "Oxirgi insident sababi nima?",
        "Oxirgi insident nima uchun bo'lgan?",
        "Oxirgi insidentda qaysi playbook bajarilgan?",
        "Oxirgi insidentni kim yopdi?",
        "Oxirgi insidentni yop",
        "Hal qilingan oxirgi insident qaysi?",
        "Yonib turgan oxirgi alert qaysi serverda?",
        "Oxirgi insident qachon hal bo'lgan?",
        "When was the last incident resolved?",
        "Oxirgi insidentlar",
        "Disk bo'yicha oxirgi alert qaysi serverda?",
        "Kecha oxirgi insident qaysi serverda bo'lgan?",
        "Oxirgi alert soni nechta?",
        "Oxirgi kritik bo'lmagan alert qaysi?",
        "web-01 va db-01 dagi oxirgi alert",
    ],
)
def test_more_than_the_latest_row_is_asked(question: str) -> None:
    assert grounding.latest_one(question, HOSTS) is None


@pytest.mark.parametrize(
    ("args", "question", "family"),
    [
        ({}, "Xotira bo'yicha alert bormi?", "mem"),
        ({"rule_key": "disk_warn"}, "Disk bo'yicha ogohlantirish bormi?", "disk"),
        ({"hostname": "web-01"}, "web-01 da CPU alerti bormi?", "cpu"),
        ({"rule_key": "disk_warn"}, "disk_warn qoidasi bo'yicha alert bormi?", None),
        ({}, "CPU va disk alertlari", None),
        ({}, "Alertlar bormi?", None),
        ({}, "Xotira to'lgani haqidagi alertni kim ko'rdi?", None),
    ],
)
def test_the_subject_of_the_alerts(
    args: dict[str, object], question: str, family: str | None
) -> None:
    found = grounding.asked_family(T.validate_args("list_alerts", args, ENUMS), question)
    assert (found[0] if found else None) == family


async def test_alerts_of_another_subject_are_not_read(engine: AsyncEngine) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=3000)
        for question, args, hosts in (
            ("Xotira bo'yicha alert bormi?", {}, set()),
            # one rule of the subject would leave out the other ("disk_warn")
            ("Disk bo'yicha ogohlantirish bormi?", {"rule_key": "disk_crit"}, {"db-01"}),
            ("Alertlar bormi?", {}, {"web-01", "db-01"}),
        ):
            ctx.question = question
            enums = replace(ctx.enums, rules=ENUMS.rules)
            parsed = T.validate_args("list_alerts", args, enums)
            block = (await T.run_tool(ctx, "list_alerts", parsed)).block
            assert block is not None and block.rows_total == len(hosts)
            assert all(host in block.text for host in hosts)


def test_hours_and_today_are_one_period() -> None:
    both = {"since_hours": 120, "to_date": "2026-12-22"}
    assert grounding.one_period(both, "Oxirgi 5 kunda nechta?", DAY) == {"since_hours": 120}
    assert grounding.one_period(both, "Bugun nechta?", DAY) == {"to_date": "2026-12-22"}
    other = {"since_hours": 24, "from_date": "2026-12-01"}
    assert grounding.one_period(other, "Nechta?", DAY) == other  # refused as before
    assert grounding.one_period(None, "Nechta?", DAY) is None


async def test_an_incident_id_is_offered_once_it_was_seen(engine: AsyncEngine) -> None:
    said = call("answer", answer="web-01 da.", citations=["d1"], insufficient_data=False)
    _, model = await answered(
        engine, "Insidentlar haqida nima deysan?", call("list_incidents"), said
    )
    assert "get_incident" not in model.tools(0) and "get_incident" in model.tools(1)
    branches = model.requests[1]["response_format"]["json_schema"]["schema"]["anyOf"]
    (branch,) = [b for b in branches if b["properties"]["tool"]["const"] == "get_incident"]
    ids = branch["properties"]["args"]["properties"]["incident_id"]["enum"]
    listed = model.told(1)
    assert len(ids) == 2 and all(f"{i}|" in listed for i in ids)
    asked = "ia79033 insidentida nima bo'lgan?"
    assert T.incident_ids([asked, "a1b2c3d ia79033", "web-01"]) == ["ia79033"]


async def test_an_id_is_not_a_server_name(engine: AsyncEngine) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=3000)
        block = (await T.run_tool(ctx, "list_incidents", T.ListIncidents())).block
    assert block is not None
    of = postcheck.id_hosts([block.text])
    assert sorted(of.values()) == ["db-01", "web-01"]
    web = next(i for i, host in of.items() if host == "web-01")
    said, renamed = postcheck.name_servers(f"Oxirgi insident «{web}» serverda.", [block.text])
    assert said == "Oxirgi insident «web-01» serverda." and renamed == [f"{web}=web-01"]
    said, _ = postcheck.name_servers(f"{web} serverida, db-01 esa toza", [block.text])
    assert said == "web-01 serverida, db-01 esa toza"
    for fine in (
        f"{web} (web-01) serverda",
        f"Insident {web} server web-01 da",
        f"Insident {web} server web-01da",
        f"web-01 serverida {web} insidenti",
        "ia00000 serverda",
    ):
        assert postcheck.name_servers(fine, [block.text]) == (fine, [])


@pytest.mark.parametrize("cut", [False, True])
async def test_a_loop_of_the_model_is_not_an_answer(engine: AsyncEngine, cut: bool) -> None:
    loop = "CPU yuklanishi " + "\u06d7 " * 60 + "."
    step = call("answer", answer=loop, citations=["d1"], insufficient_data=False)
    raw = '{"tool": "answer", "args": {"answer": "' + loop + '", "cita'
    out, _ = await answered(engine, "Nechta alert bor?", call("list_alerts"), raw if cut else step)
    assert out.status == "error" and "\u06d7" not in out.answer
    assert {"flag": "degenerate_answer"} in out.flags


@pytest.mark.parametrize(
    ("said", "loop"),
    [
        ("web web web web", True),
        ("alert bor alert bor alert bor alert bor", True),
        ("web-01, " * 12, True),
        (
            "Serverda CPU yuklanishi yuqori bo'lgani uchun javob sekinlashgan va buni tekshirish. "
            * 3,
            True,
        ),
        ("db-01 da 6 ta alert: " + ", ".join(["disk_warn"] * 6) + ".", False),
        (
            "\u26a0\ufe0f web-01, \u26a0\ufe0f db-01, \u26a0\ufe0f file-01, \u26a0\ufe0f app-01.",
            False,
        ),
        ("Ha, ha, ha.", False),
        ("web-01: cpu_high, web-02: cpu_high, web-03: cpu_high, web-04: cpu_high.", False),
        ("db-01 da 1 ta, db-02 da 1 ta, db-03 da 1 ta, db-04 da 1 ta, db-05 da 1 ta.", False),
        ("Insident 00000000-0000-0000-0000-000000000000, 1000000 bayt.", False),
        ("Инцидент открыт на сервере web-01.", False),
    ],
)
def test_loops_are_told_from_lists(said: str, loop: bool) -> None:
    assert postcheck.degenerate(said) is loop


@pytest.mark.parametrize(
    ("cut", "status"),
    [
        ('{"tool": "answer", "args": {"answer": "2 ta alert bor.", "cita', "ok"),
        ('{"tool": "answer", "args": {"answer": "2 ta alert b', "error"),  # nothing whole to keep
    ],
)
async def test_a_final_cut_by_the_token_limit_keeps_a_whole_answer(
    engine: AsyncEngine, cut: str, status: str
) -> None:
    out, _ = await answered(engine, "Nechta alert bor?", call("list_alerts"), cut)
    assert out.status == status
    if status == "ok":
        assert out.answer == "2 ta alert bor." and out.citations == ["d1"]
        assert {"flag": "cut_after_answer"} in out.flags


@pytest.mark.parametrize(
    ("answer", "rest", "cited", "unsure"),
    [
        ("2 ta alert bor.", '", "citations": ["d1", "d', ["d1"], False),
        ("Sababini aytishga ma'lumot yetarli emas.", '", "cita', ["d1", "d2"], True),
    ],
)
async def test_a_cut_final_cites_what_it_named(
    engine: AsyncEngine, answer: str, rest: str, cited: list[str], unsure: bool
) -> None:
    cut = '{"tool": "answer", "args": {"answer": "' + answer + rest
    reads = [call("list_alerts"), call("list_incidents")]
    out, _ = await answered(engine, "Alertlar va insidentlar haqida nima deysan?", *reads, cut)
    assert [s.outcome for s in out.steps] == ["ok", "ok", "final"]
    assert out.citations == cited and out.insufficient_data is unsure


ONE_READ = {
    "list_alerts": [
        "Alertlar qaysi serverlarda?", "Critical darajadagi alertlar nechta?",
        "Eng jiddiy ogohlantirish qaysi serverda?", "Xotira bo'yicha alert bormi?",
        "Oxirgi bir soatda yangi alert chiqdimi?", "Any alerts in the last 2h?",
        "2026-11-29 kuni 'service_down' qoidasi bo'yicha nechta alert ochilgan?",
        "Which servers have firing alerts?", "Какие алерты сейчас?",
    ],
    "list_incidents": [
        "Hal bo'lmagan insidentlarni sanab bering", "Are there any open incidents?",
        "Oxirgi 5 kunda hal qilingan insident qaysi serverda edi?",
        "web-01da 2026-11-29 kuni nechta insident ochilgan?",
    ],
    "list_actions": ["Kecha qanday amallar bajarilgan?", "web-01 da qaysi playbooklar bajarildi?"],
    "get_server_status": ["web-01 hozir ishlayaptimi?", "How is web-01?"],
    "get_metric_summary": ["web-01 da oxirgi 30 daqiqada o'rtacha CPU yuklanishi qancha?"],
}  # fmt: skip
MORE_THAN_ONE_READ = {
    "list_alerts": [
        "Nega alertlar ko'paydi?", "Alertlar va insidentlar nechta?",
        "Birinchi alert qachon chiqqan?", "Eng eski alert qaysi?",
        "Bugun kechagidan ko'p alert bormi?", "Alertlar haqida yozuv bormi?",
        "Alertlar bormi? Nima qilay?", "Alertlar bormi va serverlar onlaynmi?",
        "Is there an alert and what is the CPU now?", "Nechta alert bor, CPU qancha?",
        "Сколько длится алерт?", "Есть ли алерты и что делать?", "Ochiq insidentlar nechta?",
        "01a2308b-2a61-7e4f-b9ef-3348a55a4a01 insidentida nechta alert bor?",
        "web-01 va db-01 alertlari nechta?", "Fix the alerts on web-01",
        "web-01 alertlarini hal qil",
    ],
    "list_incidents": [
        "Oxirgi insident qanday hal qilingan?", "Oxirgi insidentni kim yopdi?",
        "Oxirgi insident haqida to'liq ma'lumot ber", "How was the last incident fixed?",
        "Eng uzoq davom etgan insident qaysi?", "Из-за чего был последний инцидент?",
    ],
    "get_server_status": [
        "web-01 muammosini hal qil", "web-01 dagi muammoni tuzatib ber",
        "web-01 diski holati qanday?",
        "web-01 va baza serveri holati qanday?", "web-01 dan boshqa serverlar holati qanday?",
        "web-01 qachon oflayn bo'lgan?", "web-01 kecha qanday holatda edi?",
    ],
    "get_metric_summary": [
        "web-01 RAM bandligi qancha?", "web-01 CPU va RAM qancha?", "CPU necha foiz?",
        "web-01 CPU kechagiga qaraganda qancha oshdi?", "web-01 CPU soat 14:00 da qancha edi?",
        "web-01 CPU qancha, qolgan serverlarda-chi?",
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    ("tool", "question", "enough"),
    [(tool, q, True) for tool, asked in ONE_READ.items() for q in asked]
    + [(tool, q, False) for tool, asked in MORE_THAN_ONE_READ.items() for q in asked],
)
def test_when_one_read_is_the_whole_answer(tool: str, question: str, enough: bool) -> None:
    args: dict[str, object] = {}
    if tool == "get_metric_summary":
        args = {"hostname": "web-01", "metric": "cpu.percent", "window_minutes": 15}
    elif tool == "get_server_status":
        args = {"hostname": "web-01"}
    known = [h for h in HOSTS if h in question]
    parsed = T.validate_args(tool, args, ENUMS)
    assert grounding.answered_by(tool, parsed, question, known) is enough


@pytest.mark.parametrize(
    ("value", "question", "kept"),
    [
        ("resolved", "Yechilgan insidentlar qaysilar?", True),
        ("resolved", "Tugatilgan insidentlarni ko'rsat", True),
        ("resolved", "Solved incidents", True),
        ("resolved", "Which incidents are done?", True),
        ("resolved", "Unresolved incidents", False),
        ("resolved", "Yechilmagan insidentlar", False),
        ("resolved", "Нерешенные инциденты", False),
        ("open", "Latest ongoing incident", True),
        ("open", "Oxirgi yechilmagan insident", True),
        ("open", "Последний незакрытый инцидент", True),
        ("open", "Oxirgi insident", False),
    ],
)
def test_a_state_the_question_names_is_kept(value: str, question: str, kept: bool) -> None:
    assert ("status" in widened("list_incidents", {"status": value}, question)[0]) is kept


@pytest.mark.parametrize(
    ("question", "metric"),
    [
        ("Qaysi serverda disk to'lib qolyapti?", "disk.used_percent"),
        ("Qaysi serverda CPU eng yuqori?", "cpu.percent"),
        ("Qaysi serverda CPU eng past?", "cpu.percent"),
        ("Hozir qaysi serverning xotirasi eng ko'p band?", "mem.percent"),
        ("Which server has the highest CPU usage?", "cpu.percent"),
        ("На каком сервере самая высокая загрузка?", None),  # "загрузка" of what?
        ("Kecha qaysi serverda CPU eng yuqori edi?", None),  # a period
        ("Qaysi serverda CPU alertlari ko'p?", None),
        ("Qaysi serverda CPU va RAM yuqori?", None),
        ("Qaysi serverda disk almashtirilgan?", None),
        ("web-01 da CPU qancha?", None),
    ],
)
def test_one_metric_over_every_server_needs_the_whole_question(
    question: str, metric: str | None
) -> None:
    spec = facts.detect(question, HOSTS, NOW)
    assert (spec.metric if spec and spec.kind == "fleet" else None) == metric


async def test_one_metric_over_every_server(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        app_01 = await add_server(conn, "app-01", "web", status="offline")
        soon, _ = await add_alert(conn, app_01, "disk_forecast", "/", "warning", now=NOW)
        await conn.execute(
            text(
                "UPDATE alerts SET metric = 'disk.used_percent', detector = 'forecast', "
                "observed_value = 1800 WHERE id = :a"
            ),
            {"a": soon},
        )
        file_01 = await add_server(conn, "file-01", "file", status="offline")
        for host, mount, value in (
            ("db-01", "/", 40),
            ("db-01", "/var", 86.44),
            ("app-01", "/", 7),
        ):
            await conn.execute(
                text(
                    "INSERT INTO metric_samples (server_id, ts, metric, label, value) SELECT id, "
                    ":t, 'disk.used_percent', :l, :v FROM servers WHERE hostname = :h"
                ),
                {"t": NOW, "l": mount, "v": value, "h": host},
            )
        await conn.execute(  # too old to be "now"
            text(
                "INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                "VALUES (:s, :t, 'disk.used_percent', '/', 99)"
            ),
            {"s": file_01, "t": NOW - timedelta(minutes=30)},
        )
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)
        out = await orch.run("Qaysi serverda disk eng ko'p band?", NOW)
        assert out.answer.splitlines() == [
            "Disk bandligi, eng yuqoridan eng pastga (oxirgi 15 daqiqadagi so'nggi o'lchov):",
            "- db-01: 86.4 % (/var, eng yuqori)",
            "- app-01: 7 % (/, offline, eng past)",
            "- o'lchov yo'q: file-01 (offline), web-01 (online)",
            # a forecast alert holds seconds: never shown as percent
            "- yonib turgan alertlar: app-01: disk_forecast (warning, 1800 s, /), "
            "db-01: disk_warn (warning, 86.4%, /var)",
        ]
        assert out.citations == ["d1"] and out.steps[0].tool == "get_metric_summary"
        ram = await orch.run("Qaysi serverda RAM eng yuqori?", NOW)
        assert ram.answer == "RAM bandligi bo'yicha oxirgi 15 daqiqada o'lchov yo'q."


async def test_a_question_about_two_servers_may_read_on_once(engine: AsyncEngine) -> None:
    again = call("list_alerts", hostname="web-01")
    out, model = await answered(
        engine, "web-01 va db-01 alertlari qanday?", call("list_alerts"), again, again, SAID
    )
    assert [s.outcome for s in out.steps[:3]] == ["ok", "duplicate", "duplicate"]
    assert "boshqa vosita" in model.told(2) and "get_server_status" in model.tools(2)
    assert "Endi javob bering." in model.told(3) and model.tools(3) == FINALS


async def test_the_model_does_not_choose_the_server_of_a_metric(engine: AsyncEngine) -> None:
    guess = call("get_metric_summary", hostname="db-01", metric="mem.percent", window_minutes=60)
    out, model = await answered(engine, "Swap qancha band?", guess)
    assert out.answer == CLARIFY_SERVER and out.insufficient_data and not out.blocks
    assert [(s.outcome, s.note) for s in out.steps] == [("refused", "server_not_named")]
    assert len(model.requests) == 1


INCIDENTS, ALERTS = "list_incidents", "list_alerts"


@pytest.mark.parametrize(
    ("tool", "args", "question", "newest"),
    [
        (INCIDENTS, {}, "Oxirgi insident qaysi serverda bo'lgan?", True),
        (INCIDENTS, {}, "What was the last incident?", True),
        (INCIDENTS, {}, "Oxirgi insident qachon bo'lgan?", True),
        (INCIDENTS, {"status": "resolved"}, "Oxirgi hal qilingan insident qaysi serverda?", True),
        (INCIDENTS, {"hostname": "web-01"}, "web-01 dagi oxirgi insident haqida ayt", True),
        (ALERTS, {}, "Eng oxirgi alert qaysi serverda chiqqan?", True),
        (ALERTS, {"severity": "critical"}, "What was the last critical alert?", True),
        # one row of any kind would hide the one that is asked for
        (INCIDENTS, {}, "Oxirgi hal qilingan insident qaysi serverda?", False),
        (ALERTS, {}, "What was the last critical alert?", False),
        (INCIDENTS, {}, "web-01 dagi oxirgi insident haqida ayt", False),
        # several rows are needed
        (INCIDENTS, {}, "Oxirgi insidentlar", False),
        (INCIDENTS, {}, "Latest incidents", False),
        (INCIDENTS, {}, "Oxirgi 3 insident", False),
        (INCIDENTS, {}, "Oxirgi 5 kunda ochilgan insident qaysi serverda edi?", False),
        (INCIDENTS, {}, "Oxirgi insident va ochiq insidentlar nechta?", False),
        (INCIDENTS, {}, "web-01 va db-01 dagi oxirgi insidentni ko'rsat", False),
        (INCIDENTS, {}, "Compare the last incident with the one before it", False),
        (INCIDENTS, {}, "Oxirgi insident va undan oldingisini solishtir", False),
        (INCIDENTS, {}, "What happened since the last incident?", False),
        (INCIDENTS, {}, "Последний инцидент по каждому серверу", False),
        (ALERTS, {}, "Har bir serverdagi oxirgi alert qaysi?", False),
        (ALERTS, {}, "Hamma serverlardagi oxirgi alert qaysi?", False),
        (ALERTS, {}, "What was the last alert on each server?", False),
        (ALERTS, {}, "Oxirgi alert necha marta chiqqan?", False),
        (ALERTS, {}, "Oxirgi bir soatda yangi alert chiqdimi?", False),
        ("list_actions", {}, "Oxirgi amal qaysi?", False),
    ],
)
def test_the_latest_one_is_not_the_latest_ones(
    tool: str, args: dict[str, object], question: str, newest: bool
) -> None:
    assert grounding.newest_only(tool, T.validate_args(tool, args, ENUMS), question) is newest


@pytest.mark.parametrize(
    ("tool", "question", "new"),
    [
        (ALERTS, "Oxirgi bir soatda yangi alert chiqdimi?", True),
        (ALERTS, "Oxirgi 3 soatda yangi alert bo'ldimi?", True),
        (ALERTS, "Yangi alert bormi?", True),
        (ALERTS, "Did any alert start today?", True),
        (ALERTS, "Bugun qanday alertlar chiqdi?", True),
        (INCIDENTS, "Yangi insident bormi?", True),
        (INCIDENTS, "Bugun insident ochildimi?", True),
        (ALERTS, "Oxirgi 2 soatda alertlar bormi?", False),
        (ALERTS, "Qaysi alertlar chiqqan?", False),
        (ALERTS, "Yangi yil bilan! Alertlar bormi?", False),
        (ALERTS, "Yangi serverda nechta alert bor?", False),
        (ALERTS, "Are any alerts still open this morning?", False),
        (ALERTS, "Bugun yonib turgan alertlarni chiqarib ber", False),
        (ALERTS, "Bugungi alertlarni chiqarib ber", False),
        (ALERTS, "Hozir yonib turgan alertlar qachon boshlangan, bugunmi?", False),
        (ALERTS, "Alertlarni bugun kim ko'rib chiqdi?", False),
        (ALERTS, "Yangi alertlar va hali yonib turganlarini ko'rsat", False),
        (INCIDENTS, "Are there any incidents still open today?", False),
        (INCIDENTS, "Hal bo'lmagan insidentlar", False),
    ],
)
def test_new_ones_began_in_the_period(tool: str, question: str, new: bool) -> None:
    assert grounding.asks_new(tool, T.validate_args(tool, {}, ENUMS), question) is new


async def test_the_latest_one_and_the_new_ones(engine: AsyncEngine) -> None:
    await seed(engine)  # web-01 and db-01 both fire and have an open incident
    async with engine.begin() as conn:
        for table, column in (("alerts", "started_at"), ("incidents", "detected_at")):
            await conn.execute(
                text(
                    f"UPDATE {table} SET {column} = :t WHERE server_id = "
                    "(SELECT id FROM servers WHERE hostname = 'db-01')"
                ),
                {"t": NOW - timedelta(days=9)},
            )

    async def rows(tool: str, question: str, **args: object) -> tuple[str, int]:
        async with ro_conn() as ro:
            ctx = await tool_ctx(ro, now=NOW + timedelta(minutes=5))
            ctx.question = question
            parsed = T.validate_args(tool, args, ctx.enums)
            block = (await T.run_tool(ctx, tool, parsed)).block
        assert block is not None
        return block.text, block.rows_total

    for tool, noun in (("list_alerts", "alert"), ("list_incidents", "insident")):
        body, total = await rows(tool, f"Oxirgi {noun} qaysi serverda?", since_hours=720)
        assert (
            total == 1
            and "web-01" in body
            and "db-01" not in body
            and grounding.NEWEST_NOTE in body
        )
        body, total = await rows(tool, f"Yangi {noun} bormi?")
        assert total == 1 and "web-01" in body and "db-01" not in body
        assert (await rows(tool, f"Hozir {noun}lar bormi?"))[1] == 2
        # the newest row is of another severity than the one that is asked for: nothing is hidden
        body, total = await rows(tool, f"Oxirgi warning {noun} qaysi serverda?", since_hours=720)
        assert total == 2 and "db-01" in body
    question = "Oxirgi bir soatda yangi alert chiqdimi?"
    body, total = await rows("list_alerts", question, since_hours=1)
    assert total == 1 and grounding.NEW_NOTE in body and "db-01" not in body


def test_a_new_alert_may_be_resolved_already() -> None:
    args = {"state": "firing", "since_hours": 1}
    assert widened("list_alerts", args, "Oxirgi bir soatda yangi alert chiqdimi?")[0] == {
        "since_hours": 1
    }
    asked = "Oxirgi bir soatda chiqqan yangi alertlardan qaysilari hali yonib turibdi?"
    assert widened("list_alerts", args, asked)[0] == args


def test_the_state_of_the_latest_one_is_what_is_asked() -> None:
    month = {"since_hours": 720}
    for args, question, kept in (
        ({"status": "resolved"}, "Oxirgi insident hal bo'lganmi?", {}),
        ({"status": "resolved"}, "Is the last incident resolved?", {}),
        ({"status": "resolved"}, "Oxirgi hal qilingan insident qaysi?", {"status": "resolved"}),
        ({"status": "open"}, "Oxirgi ochiq insident qaysi?", {"status": "open"}),
        ({"status": "resolved"}, "Hal qilingan oxirgi insident", {"status": "resolved"}),
        ({"status": "resolved"}, "Oxirgi insident yopilgan?", {}),
        ({"status": "resolved"}, "Oxirgi insident hal qilingan, to'g'rimi?", {}),
        ({"status": "resolved"}, "Did the last incident get resolved?", {}),
        ({"status": "resolved"}, "Tell me if the last incident is resolved", {}),
        ({"status": "open"}, "Oxirgi insident hali ochiq?", {}),
    ):
        assert widened("list_incidents", args, question)[0] == {**month, **kept}
    asked = "Oxirgi alert hali yonib turibdimi?"
    assert widened("list_alerts", {"state": "firing"}, asked)[0] == month


def test_the_newest_row_does_not_stand_for_the_list() -> None:
    args = T.validate_args("list_incidents", {}, ENUMS)
    later = T.validate_args("list_incidents", {"hostname": "db-01"}, ENUMS)
    for body, within in (
        (f"<data>\n{{'izoh': '{grounding.NEWEST_NOTE}'}}", None),
        ("<data>", "d1"),
    ):
        block = Block("d1", body, 1, 1, 10)
        assert grounding.contained("list_incidents", later, [("list_incidents", args, block)]) == (
            within
        )


@pytest.mark.parametrize(
    ("question", "hosts"),
    [
        ("web-01 va db-01 dan qaysi birida ahvol yomonroq?", ("web-01", "db-01")),
        ("Which is worse, web-01 or db-01?", ("web-01", "db-01")),
        ("Qaysi serverda ahvol eng yomon?", ()),
        ("Which server has problems?", ()),
        ("Which of web-01 and db-01 is worse off?", ("web-01", "db-01")),
        ("Which server is worse off, web-01 or db-01?", ("web-01", "db-01")),
        ("Qaysi server muammosiz?", None),
        ("Qaysi serverlar muammosiz ishlayapti?", None),
        ("Qaysi serverda ahvol yomonmas?", None),
        ("Qaysi serverda muammo yo'q?", None),
        ("Qaysi serverda kecha muammo bo'ldi?", None),
        ("Qaysi serverda muammo bor, tuzatib ber", None),
        ("Which problem is worst?", None),
        ("Qaysi biri yomonroq?", None),
        ("web-01 va db-01 dan qaysi biri nega yomon?", None),
    ],
)
def test_which_server_is_worse_off(question: str, hosts: tuple[str, ...] | None) -> None:
    spec = facts.detect(question, HOSTS, NOW)
    assert (spec.hosts if spec and spec.kind == "worst" else None) == hosts


async def test_the_worst_server_comes_first(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        await add_server(conn, "app-01", "web")
        await add_server(conn, "file-01", "file", status="offline")
    async with ro_conn() as ro:

        async def said(question: str) -> list[str]:
            ctx = await tool_ctx(ro)
            # the model's address is a closed port: the answer comes from code
            llm = LlmClient("http://127.0.0.1:9")
            out = await Orchestrator(get_settings(), llm, ctx, lambda _: None).run(question, NOW)
            assert out.status == "ok" and out.steps[0].tool == "get_server_status"
            return out.answer.splitlines()

        everyone = await said("Qaysi serverda ahvol eng yomon?")
        assert everyone[1:-1] == [
            "1. file-01: offline",
            "2. web-01: online, cpu_high (critical), hal bo'lmagan insidentlar: 1 ta",
            "3. db-01: online, disk_warn (warning), hal bo'lmagan insidentlar: 1 ta",
            "Muammosiz: app-01",
        ]
        two = await said("db-01 va web-01 dan qaysi birida ahvol yomonroq?")
        assert [line.split(":")[0] for line in two[1:-1]] == ["1. web-01", "2. db-01"]
        most = await said("Qaysi serverda eng ko'p muammo bor?")
        assert [line.split(":")[0] for line in most[1:4]] == ["1. web-01", "2. db-01", "3. file-01"]
        assert "soni" in most[-1]
        fine = await said("app-01 va web-01 dan qaysi biri yomonroq?")
        assert fine[1].startswith("1. web-01") and fine[2] == "Muammosiz: app-01"


async def test_the_cause_of_the_latest_incident_of_one_server(engine: AsyncEngine) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        for host, rule in (("web-01", "cpu_high"), ("db-01", "disk_warn")):
            args = {"latest_cause": True, "hostname": host}
            parsed = T.validate_args("get_incident", args, ctx.enums, code_selected=True)
            block = (await T.run_tool(ctx, "get_incident", parsed)).block
            assert block is not None and host in block.text and rule in block.text
        with pytest.raises(ValueError):
            T.validate_args(
                "get_incident", {**args, "hostname": "x-01"}, ctx.enums, code_selected=True
            )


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
        # one of many or all of them, not one unnamed server
        ("get_metric_summary", "CPU 90 foizdan oshgan server bormi?", False),
        ("get_metric_summary", "Server bormi xotirasi to'lgan?", False),
        ("get_metric_summary", "Is there a server with high CPU?", False),
        ("get_metric_summary", "Есть сервер с высокой загрузкой CPU?", False),
        ("get_metric_summary", "Ikkala serverda CPU qancha?", False),
        ("get_metric_summary", "3 ta server CPU si qancha?", False),
        ("get_metric_summary", "Butun infratuzilmada CPU qancha?", False),
        ("get_metric_summary", "CPU necha foiz?", True),
        ("get_metric_summary", "Какая загрузка ЦП?", True),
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


async def test_overview_names_every_server_that_is_not_online(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        await add_server(conn, "app-01", "web", status="maintenance")
        await add_server(conn, "app-02", "web", status="unknown")
        for n in range(3, 13):
            await add_server(conn, f"app-{n:02}", "web", status="offline")
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)
        out = await orch.run("Hamma serverlar ishlayaptimi?", NOW)
    first, away = out.answer.splitlines()[:2]
    assert first == "Hozirgi holat: 14 ta faol serverdan 2 tasi onlayn."
    assert away.startswith("- onlayn emas: app-01 (maintenance), app-02 (unknown), app-03 (")
    assert away.endswith("va yana 2 ta") and "app-12" in out.blocks[0].text
