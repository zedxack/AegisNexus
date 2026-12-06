"""Stage 11a-4, ADR 0011 amendment T2 ("hisob kodda, til modelda"): deterministic parts of the
assistant, against real rows through the real read-only role (no mocks). The model is never
reached in these tests: the LLM URL points at a closed port, so any model call would turn the
outcome into an `llm_unavailable` error."""

import json
from dataclasses import replace

from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import tools as T
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import Event, Orchestrator, named_hosts
from app.assistant.prompts import step_schema
from app.core.config import get_settings
from tests.assistant_helpers import NOW, many_alerts, ro_conn, seed, tool_ctx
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
    assert out.status == "refused"
    assert "Bunday server yo'q: mail-01" in out.answer and "web-01" in out.answer
    assert out.flags == [{"flag": "unknown_host", "hosts": ["mail-01"]}]
    assert [(s.tool, s.outcome, s.note) for s in out.steps] == [
        ("cannot_do", "final", "unknown_host_guard")
    ]
    assert "llm" not in json.dumps(out.flags) and out.blocks == []
    assert [e.data["tool"] for e in events if e.kind == "step"] == ["cannot_do"]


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
    orch.question = "web-01 ning holati qanday?"  # not a count question
    assert flags("Jami 9 ta alert bo'lgan.") == []
