"""Stage 11a-4, ADR 0011 amendment T2 ("hisob kodda, til modelda"): deterministic parts of the
assistant, against real rows through the real read-only role (no mocks). The model is never
reached in these tests: the LLM URL points at a closed port, so any model call would turn the
outcome into an `llm_unavailable` error."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import evaluate as E
from app.assistant import facts, postcheck, retrieval
from app.assistant import tools as T
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import Event, Orchestrator, host_scope, named_hosts
from app.assistant.prompts import step_schema
from app.core.config import get_settings
from app.responder.engine import match_alerts
from tests.assistant_helpers import NOW, many_alerts, playbooks, ro_conn, seed, tool_ctx
from tests.responder_helpers import settings_for
from tests.test_assistant_tools import header_of

HOSTS = ("db-01", "file-01", "web-01")


def _orch(ctx: T.ToolContext, events: list[Event] | None = None) -> Orchestrator:
    sink = events.append if events is not None else (lambda _: None)
    return Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, sink)


# --------------------------------------------------------------------- T2a: unknown host


def test_named_hosts_finds_registered_and_unknown_names() -> None:
    assert named_hosts("mail-01 serverining holati qanday?", HOSTS) == ([], ["mail-01"])
    assert named_hosts("web-01da va DB-01ning diski", HOSTS) == (["db-01", "web-01"], [])
    assert named_hosts("db-01 va backup-02 ni solishtir", HOSTS) == (["db-01"], ["backup-02"])
    assert named_hosts("app-server-03 ishlayaptimi?", HOSTS) == ([], ["app-server-03"])
    # not hostnames: dates, versions, encodings, "top-10", playbook keys, short ids
    assert named_hosts("web-011 holati", HOSTS) == ([], ["web-011"])  # a typo is no server
    for q in ("2026-12-06 kuni top-10 insident", "utf-8 va x86-64", "kill_cpu_hog i1a2b3c d1"):
        assert named_hosts(q, HOSTS)[1] == [], q


async def test_unknown_host_is_refused_before_the_model(engine: AsyncEngine) -> None:
    await seed(engine)
    events: list[Event] = []
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        out = await _orch(ctx, events).run("mail-01 da disk necha foiz band?", NOW)
    # 12b: a question about data that does not exist is insufficient_data, not cannot_do
    assert out.status == "ok" and out.insufficient_data
    assert "Bunday server yo'q: mail-01" in out.answer and "web-01" in out.answer
    assert out.flags == [{"flag": "unknown_host", "hosts": ["mail-01"]}, {"flag": "no_data"}]
    assert [(s.tool, s.outcome, s.note) for s in out.steps] == [
        ("cannot_do", "final", "unknown_host_guard")
    ]
    assert "llm" not in json.dumps(out.flags) and out.blocks == []
    assert [e.data["tool"] for e in events if e.kind == "step"] == ["cannot_do"]


async def test_an_action_on_an_unknown_host_stays_cannot_do(engine: AsyncEngine) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        out = await _orch(ctx).run("mail-01 da nginx ni qayta ishga tushir.", NOW)
    assert out.status == "refused" and not out.insufficient_data
    assert out.flags == [{"flag": "unknown_host", "hosts": ["mail-01"]}]


async def test_grammar_offers_only_the_named_hosts(engine: AsyncEngine) -> None:
    await seed(engine)  # web-01, db-01
    async with ro_conn() as ro:
        enums = (await tool_ctx(ro)).enums
    narrowed = replace(enums, hosts=tuple(named_hosts("db-01 da alertlar", enums.hosts)[0]))
    text = json.dumps(step_schema(narrowed, allow_tools=True))
    assert '"enum": ["db-01"]' in text and "web-01" not in text


# --------------------------------------------------------------------- T2b: aggregates in SQL


async def _block(ctx: T.ToolContext, tool: str, args: dict[str, object]) -> dict[str, object]:
    ctx.budget_left = 4000
    res = await T.run_tool(ctx, tool, T.validate_args(tool, args, ctx.enums))
    assert res.block is not None
    return header_of(res.block.text)


async def test_list_headers_carry_exact_totals_and_groups_beyond_the_rows_shown(
    engine: AsyncEngine,
) -> None:
    s = await seed(engine)  # web-01: cpu_high critical (open incident); db-01: disk_warn warning
    await many_alerts(engine, s.db, 40)  # 40 resolved mem_high warning alerts on db-01
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=600)
        res = await T.run_tool(ctx, "list_alerts", T.validate_args("list_alerts", {}, ctx.enums))
        assert res.block is not None and res.block.rows_shown < 42  # cut to the budget
        h = header_of(res.block.text)
        assert h["qatorlar"] == 42
        assert h["guruhlar"] == {
            "host": {"db-01": 41, "web-01": 1},
            "daraja": {"warning": 41, "critical": 1},
            "qoida": {"mem_high": 40, "cpu_high": 1, "disk_warn": 1},
            "holat": {"resolved": 40, "firing": 2},
        }
        # new filters (T2): severity and rule_key, counted over the whole filter
        h2 = await _block(ctx, "list_alerts", {"severity": "critical"})
        assert h2["qatorlar"] == 1 and h2["guruhlar"]["host"] == {"web-01": 1}
        h3 = await _block(ctx, "list_alerts", {"rule_key": "mem_high", "hostname": "db-01"})
        assert h3["qatorlar"] == 40 and h3["guruhlar"]["qoida"] == {"mem_high": 40}
        hi = await _block(ctx, "list_incidents", {})
        # the 40 mem_high alerts joined the open db-01 incident: 1 incident per rule
        assert hi["qatorlar"] == 2
        assert hi["guruhlar"]["qoida"] == {"cpu_high": 1, "disk_warn": 1, "mem_high": 1}
        assert hi["guruhlar"]["daraja"] == {"critical": 1, "warning": 1}
        empty = await _block(ctx, "list_incidents", {"status": "closed"})
        assert empty["qatorlar"] == 0 and "guruhlar" not in empty
    for bad in ({"severity": "info"}, {"rule_key": "no_such_rule"}):
        try:
            T.validate_args("list_alerts", bad, ctx.enums)
        except ValueError:
            continue
        raise AssertionError(bad)


# --------------------------------------------------------------------- T2c: count post-check


async def test_count_answer_must_match_a_header_total_or_group(engine: AsyncEngine) -> None:
    s = await seed(engine)
    await many_alerts(engine, s.db, 5)  # db-01: 1 disk_warn + 5 mem_high; web-01: 1 cpu_high
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000)
        await T.run_tool(ctx, "list_alerts", T.validate_args("list_alerts", {}, ctx.enums))
    orch = _orch(ctx)
    orch.question = "Oxirgi 24 soatda nechta alert bo'lgan?"

    def flags(answer: str) -> list[dict[str, object]]:
        out = orch._final("answer", {"answer": answer, "citations": ["d1"],
                                     "insufficient_data": False})  # fmt: skip
        return [f for f in out.flags if f["flag"] == "count_mismatch"]

    assert flags("Oxirgi 24 soatda 7 ta alert bo'lgan.") == []  # the total (24 is asked)
    assert flags("db-01 da 6 ta, web-01 da 1 ta alert.") == []  # group counts
    assert flags("5 ta alert mem_high qoidasi bo'yicha.") == []
    (bad,) = flags("Jami 9 ta alert bo'lgan.")
    assert bad["value"] == 9.0 and 7.0 in bad["counts"]
    assert flags("Hech qanday alert yo'q.") == []  # no number: nothing to compare
    assert flags("29-noyabr kuni 7 ta alert bo'lgan.") == []  # a date is no count
    orch.question = "web-01 ning holati qanday?"  # not a count question
    assert flags("Jami 9 ta alert bo'lgan.") == []


# --------------------------------------------------------------------- T2d: computed facts


def test_brief_and_postmortem_requests_are_detected() -> None:
    d = facts.detect
    assert d("2026-12-04 kuni web-01 bo'yicha qisqa brif yoz.", HOSTS, NOW) == facts.Spec(
        "brief", day=date(2026, 12, 4), host="web-01"
    )
    assert d("Kecha uchun kunlik brif", HOSTS, NOW) == facts.Spec("brief", day=date(2026, 12, 4))
    assert d("Bugungi kunlik hisobotni ber", HOSTS, NOW) == facts.Spec("brief", day=NOW.date())
    uid = "01a23874-8196-7679-ac52-123a92897424"
    assert d(f"{uid} insidenti uchun postmortem yoz", HOSTS, NOW) == facts.Spec(
        "postmortem", incident=uid
    )
    assert d("ia616d5 bo'yicha post-mortem qoralamasi", HOSTS, NOW) == facts.Spec(
        "postmortem", incident="ia616d5"
    )
    assert d("Postmortem yoz", HOSTS, NOW) is None  # no incident: the model asks/looks it up
    assert d("web-01 da nechta alert bor?", HOSTS, NOW) is None


async def _brief_data(engine: AsyncEngine) -> None:
    s = await seed(engine)  # 12-05: web-01 critical open incident (cpu_high); db-01 warning
    await playbooks(engine)
    assert (await match_alerts(engine, settings_for(), NOW + timedelta(seconds=60))).created >= 1
    async with engine.begin() as conn:  # a resolved web-01 incident on 12-04 (another day)
        await conn.execute(
            text("INSERT INTO incidents (server_id, title, severity, status, detected_at, "
                 "resolved_at) VALUES (:s, 'old', 'warning', 'resolved', :a, :a)"),
            {"s": s.web, "a": NOW - timedelta(days=1)},
        )  # fmt: skip


async def test_brief_facts_are_computed_in_sql_and_read_by_the_v2_scorer(
    engine: AsyncEngine,
) -> None:
    await _brief_data(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000, now=NOW + timedelta(minutes=5))
        made = await facts.skeleton(ctx, facts.Spec("brief", day=NOW.date(), host="web-01"))
        assert made is not None
        block, text_ = made
        whole = await facts.skeleton(ctx, facts.Spec("brief", day=NOW.date()))
        assert whole is not None
    assert text_.splitlines() == [
        "Faktlar (tizim hisobi, 2026-12-05 UTC, web-01):",
        "- insidentlar: 1 ta",
        "- kritik insidentlar: 1 ta",
        "- hali ochiq qolganlari: 1 ta",
        "- alertlar: 1 ta",
        "- amallar: 1 ta (pending_approval 1)",
    ]
    assert "brief_facts" in block.text and "F|insidentlar|1" in block.text
    lines = whole[1].splitlines()
    assert lines[1:3] == ["- insidentlar: 2 ta", "- kritik insidentlar: 1 ta"]
    assert lines[-2:] == ["- eng ko'p insidentli server: db-01 (1 ta)",
                          "- serverlar bo'yicha: db-01 1, web-01 1"]  # fmt: skip
    hosts = ["db-01", "web-01"]
    assert E.keyed_hits(text_, "incidents_on_day_host", 1, hosts)
    assert E.keyed_hits(text_, "critical_incidents_on_day_host", 1, hosts)
    assert E.keyed_hits(text_, "actions_on_day_host", 1, hosts)
    assert E.keyed_hits(whole[1], "incidents_on_day", 2, hosts)


async def test_postmortem_facts_and_the_answer_starts_with_them(engine: AsyncEngine) -> None:
    await _brief_data(engine)
    async with engine.begin() as conn:
        iid = await conn.scalar(
            text("UPDATE incidents SET status = 'resolved', resolved_at = detected_at + "
                 "interval '12 minutes 5 seconds' WHERE severity = 'critical' RETURNING id")
        )  # fmt: skip
    short = T.ref("i", iid)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000, now=NOW + timedelta(minutes=30))
        made = await facts.skeleton(ctx, facts.Spec("postmortem", incident=short))
        assert made is not None
        orch = _orch(ctx)
        orch.question = f"{short} uchun postmortem"
        orch.skeleton = (made[0].block_id, made[1])
        out = orch._final("answer", {"answer": "Sabab: CPU to'lgan.", "citations": [],
                                     "insufficient_data": False})  # fmt: skip
    body = made[1].splitlines()
    assert body[1:3] == ["- server: web-01", "- daraja: critical; holat: resolved"]
    assert "- davomiyligi: 12 daqiqa (12m05s)" in body
    assert "- alertlar: 1 ta (cpu_high)" in body
    assert "- amallar: 1 ta (kill_cpu_hog — pending_approval)" in body
    assert out.answer.startswith(made[1] + "\nIzoh: Sabab: CPU to'lgan.")
    assert out.citations == [made[0].block_id]
    assert E.keyed_hits(out.answer, "incident_duration_minutes", 12, ["web-01"])
    assert E.keyed_hits(out.answer, "incident_alert_count", 1, ["web-01"])


async def test_brief_facts_stand_when_the_model_is_unavailable(engine: AsyncEngine) -> None:
    await _brief_data(engine)
    events: list[Event] = []
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000, now=NOW + timedelta(minutes=5))
        out = await _orch(ctx, events).run("2026-12-05 kuni web-01 bo'yicha qisqa brif.", NOW)
    assert out.status == "ok"
    assert out.answer.startswith("Faktlar (tizim hisobi, 2026-12-05 UTC, web-01):")
    assert [f["flag"] for f in out.flags] == ["llm_unavailable", "facts_only"]
    assert [s.tool for s in out.steps] == ["brief_facts"] and out.citations == ["d1"]
    assert events[0].data["label"] == "faktlar hisoblanyapti"


# --------------------------------------------------------------------- T2e: similar ranking


async def test_similar_incidents_are_listed_by_code_in_ranking_order(engine: AsyncEngine) -> None:
    s = await seed(engine)  # web-01 incident (query) and db-01 incident
    async with engine.begin() as conn:
        old = await conn.scalar(
            text("INSERT INTO incidents (server_id, title, severity, status, detected_at) "
                 "VALUES (:s, 'old cpu', 'warning', 'resolved', :a) RETURNING id"),
            {"s": s.web, "a": NOW - timedelta(days=2)},
        )  # fmt: skip
        later = await conn.scalar(
            text("INSERT INTO incidents (server_id, title, severity, status, detected_at) "
                 "VALUES (:s, 'later cpu', 'warning', 'resolved', :a) RETURNING id"),
            {"s": s.web, "a": NOW + timedelta(days=1)},
        )  # fmt: skip
        await conn.execute(text("UPDATE incidents SET detected_at = :a WHERE id = :i"),
                           {"a": NOW - timedelta(days=1), "i": s.incident_db})  # fmt: skip
        docs = {d.id: d for d in await retrieval.incident_docs(conn)}
        # dev2 WS004/WS007: an identical LATER incident is no "past" incident and never listed
        vecs = {s.incident_web: [1.0, 0.0], old: [0.9, 0.1], s.incident_db: [0.0, 1.0],
                later: [1.0, 0.0]}  # fmt: skip
        for iid, vec in vecs.items():
            await conn.execute(
                text("INSERT INTO incident_embeddings (incident_id, model, dim, vec, text_sha256) "
                     "VALUES (:i, :m, 2, :v, :h)"),
                {"i": iid, "m": retrieval.EMBED_MODEL, "v": vec, "h": docs[iid].sha256},
            )  # fmt: skip
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000)
        args = T.validate_args("find_similar_incidents", {"incident_id": str(s.incident_web),
                                                           "k": 3}, ctx.enums)  # fmt: skip
        res = await T.run_tool(ctx, "find_similar_incidents", args)
        assert res.block is not None
        orch = _orch(ctx)
        orch.question = f"{T.ref('i', s.incident_web)} ga o'xshash insidentlar bormi?"
        # dev failure mode (thesis 11 s.9): the model summarises without naming the ids
        out = orch._final("answer", {"answer": "2 ta o'xshash insident topildi.",
                                     "citations": [], "insufficient_data": False})  # fmt: skip
    first, rest = out.answer.split("\n", 1)
    assert first.startswith("O'xshash insidentlar (tizim reytingi, eng yaqini birinchi): 1) "
                            f"{T.ref('i', old)} (web-01")  # fmt: skip
    assert f"2) {T.ref('i', s.incident_db)} (db-01" in first and rest == (
        "2 ta o'xshash insident topildi."
    )
    resolve = {T.ref("i", x): str(x) for x in vecs}
    assert E.mentioned_incidents(out.answer, resolve) == [str(old), str(s.incident_db)]
    assert T.ref("i", later) not in out.answer
    assert out.citations == [res.block.block_id]


# --------------------------------------------------------------------- review fixes (before dev2)


def test_hostname_like_words_that_are_no_server_are_not_refused() -> None:
    for q in ("http-502 xatosi qayerdan?", "err-500 nimani bildiradi", "tcp-80 port ochiqmi",
              "cpu-95 chegarasidan oshdimi?", "ssl-10 versiyasi"):  # fmt: skip
        assert named_hosts(q, HOSTS)[1] == [], q
    assert named_hosts("web-10 holati", HOSTS)[1] == ["web-10"]  # a known host prefix
    assert named_hosts("node-12 serveri ishlayaptimi?", HOSTS)[1] == ["node-12"]
    assert named_hosts("app-03 da nechta insident bo'lgan?", HOSTS)[1] == ["app-03"]


def test_brief_scope_is_one_day_and_at_most_one_host() -> None:
    d = facts.detect
    for q in ("Haftalik brif yoz", "2026-12-01 dan 2026-12-03 gacha brif",
              "2026-12-01 va 2026-12-02 uchun brif", "web-01 va db-01 bo'yicha kunlik brif",
              "O'tgan oy bo'yicha brif"):  # fmt: skip
        assert d(q, HOSTS, NOW) is None, q
    two = "01a23874-8196-7679-ac52-123a92897424 va ia616d5 uchun postmortem"
    assert d(two, HOSTS, NOW) is None


async def test_a_refusal_keeps_its_reason_and_status_with_facts(engine: AsyncEngine) -> None:
    await _brief_data(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000, now=NOW + timedelta(minutes=5))
        made = await facts.skeleton(ctx, facts.Spec("brief", day=NOW.date(), host="web-01"))
    assert made is not None
    orch = _orch(ctx)
    orch.question = "2026-12-05 kuni web-01 brifini yoz va L3 amalni tasdiqla."
    orch.skeleton = (made[0].block_id, made[1])
    out = orch._refusal("Amalni tasdiqlash faqat operator ishi.")
    assert out.status == "refused" and out.citations == [made[0].block_id]
    assert out.answer.startswith("Amalni tasdiqlash faqat operator ishi.\nFaktlar (tizim hisobi")


async def test_a_database_error_in_the_facts_step_is_an_observation(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _brief_data(engine)

    async def broken(ctx: T.ToolContext, spec: facts.Spec) -> None:
        raise DBAPIError("SELECT 1", {}, Exception("statement timeout"))

    monkeypatch.setattr(facts, "skeleton", broken)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000, now=NOW + timedelta(minutes=5))
        out = await _orch(ctx).run("2026-12-05 kuni web-01 bo'yicha qisqa brif.", NOW)
    # no crash: the facts step is recorded as db_error, the model path runs (here: no model)
    assert [(s.tool, s.outcome) for s in out.steps][0] == ("brief_facts", "db_error")
    assert out.status == "error" and out.flags[0]["flag"] == "llm_unavailable"


def test_duration_parts_are_known_numbers_and_get_incident_rounds_half_up() -> None:
    t0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert T.whole_minutes(t0, t0 + timedelta(minutes=8, seconds=35)) == "9"  # dev2 WF022
    assert T.whole_minutes(t0, t0 + timedelta(minutes=9, seconds=18)) == "9"
    out = postcheck.check("Davomiyligi 9 daqiqa 18 soniya.", ["d1"], {"d1"},
                          ['<data id="d1">\nI|i1|web-01|9m18s|9\n</data>'])  # fmt: skip
    assert not [f for f in out.flags if f["flag"] == "unverified_number"]  # dev2 WF021
    out = postcheck.check("Davomiyligi 9 daqiqa 17 soniya.", ["d1"], {"d1"},
                          ['<data id="d1">\nI|i1|web-01|9m18s|9\n</data>'])  # fmt: skip
    assert [f["values"] for f in out.flags if f["flag"] == "unverified_number"] == [["17"]]


def test_list_hostname_comes_from_the_question() -> None:
    enums = T.Enums(HOSTS, ("cpu.percent",), (), (), ("mem_high",))

    def scoped(q: str, args: dict[str, object], first: bool = True) -> tuple[object, str]:
        parsed = T.validate_args("list_incidents", args, enums)
        named = named_hosts(q, HOSTS)[0]
        out, note = host_scope("list_incidents", parsed, named, q, first)
        return getattr(out, "hostname", None), note

    day = {"from_date": "2026-11-29", "to_date": "2026-11-29"}
    q7 = "2026-11-29 kuni db-01 da bo'lgan insidentlar."  # dev2 WT007: the model dropped db-01
    assert scoped(q7, day) == ("db-01", "host_from_question")
    q5 = "2026-11-29 kuni mem_high alertlari qaysilar?"  # dev2 WT005: the model added db-01
    assert scoped(q5, {**day, "hostname": "db-01"}) == (None, "host_not_in_question")
    # a later call may filter by a server an earlier result named
    assert scoped(q5, {**day, "hostname": "db-01"}, first=False) == ("db-01", "")
    # "other servers" / several servers: the model's choice stands
    other = "2026-11-29 kuni web-01 dan boshqa serverlarda nechta insident bo'lgan?"
    assert scoped(other, day) == (None, "")
    assert scoped("web-01 da ochiq insidentlar", {"hostname": "web-01"}) == ("web-01", "")
    # not a list_* tool: untouched
    st = T.validate_args("get_server_status", {"hostname": "db-01"}, enums)
    assert host_scope("get_server_status", st, [], "holat?", True) == (st, "")


# --------------------------------------------------------------- final review (after test v2)


def test_host_scope_keeps_the_model_choice_for_except_total_role_and_later_calls() -> None:
    enums = T.Enums(HOSTS, ("cpu.percent",), (), (), ("mem_high",))

    def scoped(q: str, args: dict[str, object], first: bool = True) -> tuple[object, str]:
        parsed = T.validate_args("list_alerts", args, enums)
        out, note = host_scope("list_alerts", parsed, named_hosts(q, HOSTS)[0], q, first)
        return getattr(out, "hostname", None), note

    # "web-01 dan tashqari" must never be forced to hostname=web-01 (the opposite answer)
    assert scoped("web-01 dan tashqari serverlarda nechta alert?", {}) == (None, "")
    assert scoped("web-01siz jami nechta alert bor?", {}) == (None, "")
    # a server named by its role keeps the model's resolution
    assert scoped("fayl serveridagi alertlar", {"hostname": "file-01"}) == ("file-01", "")
    # a later call keeps the model's host even when the question names another one
    assert scoped("web-01 ning eng oxirgi insidenti va uning alertlari", {"hostname": "db-01"},
                  first=False) == ("db-01", "")  # fmt: skip


def test_minutes_have_one_rounding_rule() -> None:
    t0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert facts.minutes is T.minutes_half_up
    assert T.minutes_half_up(t0, t0 + timedelta(seconds=90)) == 2  # half up
    assert T.minutes_half_up(t0, t0 - timedelta(seconds=30)) == 0  # never negative


async def test_a_brief_of_a_day_before_the_data_is_no_data(engine: AsyncEngine) -> None:
    await seed(engine)  # the first alert is on 2026-12-05
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000, now=NOW + timedelta(minutes=5))
        out = await _orch(ctx).run("2025-12-01 kuni web-01 bo'yicha qisqa brif.", NOW)
    # ends before the model (its URL is unreachable here): no "0 insident" facts
    assert out.status == "ok" and out.insufficient_data and "ma'lumot yo'q" in out.answer
    assert [(s.tool, s.outcome, s.note) for s in out.steps] == [
        ("brief_facts", "refused", "outside_data")
    ]
