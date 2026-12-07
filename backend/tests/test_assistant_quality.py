"""Stage 11a-3 deterministic fixes, against real rows through the real read-only role (no mocks):
T1 date ranges + list_actions (ADR 0011 amendment), A1 unasked-filter guard, A2 evidence-bound
hypotheses, A4 tool arguments in the logged steps, A5 accept reports the existing action and the
decide() path, A6 provisional tokens. A3 (warm-up after a restart) needs the real model container:
tests/test_assistant_model.py."""

from dataclasses import replace
from datetime import date, timedelta
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import proposals
from app.assistant import tools as T
from app.assistant.llm import LlmClient
from app.assistant.orchestrator import (
    NO_EVIDENCE,
    Event,
    Orchestrator,
    Outcome,
    StepRecord,
    unasked_filter,
)
from app.assistant.postcheck import check
from app.assistant.service import Prepared, done_payload
from app.core.config import get_settings
from app.responder.engine import match_alerts
from tests.assistant_helpers import NOW, OPERATOR, playbooks, ro_conn, seed, tool_ctx
from tests.responder_helpers import settings_for
from tests.test_assistant_proposals import proposal_rows, propose
from tests.test_assistant_tools import header_of

DAY = NOW.date()  # 2026-12-05


async def incidents_on_days(engine: AsyncEngine, server: UUID, days_back: list[int]) -> None:
    async with engine.begin() as conn:
        for k, d in enumerate(days_back):
            await conn.execute(
                text(
                    "INSERT INTO incidents (server_id, title, severity, status, detected_at, "
                    "resolved_at) VALUES (:s, :t, 'warning', 'resolved', :at, :at)"
                ),
                {"s": server, "t": f"old {k}", "at": NOW - timedelta(days=d, hours=1)},
            )


# --------------------------------------------------------------------- T1: dates, list_actions


async def test_date_range_selects_whole_utc_days(engine: AsyncEngine) -> None:
    s = await seed(engine)  # one open incident per server at NOW (2026-12-05 12:00)
    await incidents_on_days(engine, s.web, [1, 1, 1, 2, 9])  # 3 on 12-04, 1 on 12-03, 1 on 11-26
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)

        async def count(args: dict[str, Any]) -> int:
            ctx.budget_left = 10_000  # utf8 bytes stand in for tokens here
            res = await T.run_tool(
                ctx, "list_incidents", T.validate_args("list_incidents", args, ctx.enums)
            )
            assert res.block is not None
            return int(header_of(res.block.text)["qatorlar"])

        assert await count({"to_date": "2026-12-04"}) == 3  # to_date alone = that one day
        assert await count({"from_date": "2026-12-03", "to_date": "2026-12-04"}) == 4
        assert await count({"from_date": "2026-12-04"}) == 5  # until today: + 2 of 12-05
        assert await count({"hostname": "web-01", "to_date": "2026-12-05"}) == 1
        assert await count({"since_hours": 24}) == 2  # the relative window is unchanged
        with pytest.raises(T.ToolRefused, match="hali kelmagan"):
            await T.run_tool(
                ctx,
                "list_incidents",
                T.validate_args("list_incidents", {"from_date": "2026-12-06"}, ctx.enums),
            )
    bad = [
        {"since_hours": 24, "from_date": "2026-12-01"},  # never both
        {"from_date": "2026-12-04", "to_date": "2026-12-03"},
        {"from_date": "2026-10-01", "to_date": "2026-12-01"},  # > 31 days
        {"from_date": "12/04/2026"},
    ]
    for args in bad:
        with pytest.raises((ValidationError, ValueError)):
            T.validate_args("list_incidents", args, ctx.enums)


async def test_dated_list_alerts_drops_the_firing_shortcut(engine: AsyncEngine) -> None:
    await seed(engine)  # two FIRING alerts started at NOW
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        # the data is older than this seed in the product; 12-04 must not be "before the data"
        ctx.enums = replace(ctx.enums, data_start=date(2026, 12, 1))
        res = await T.run_tool(
            ctx, "list_alerts", T.validate_args("list_alerts", {"to_date": "2026-12-04"}, ctx.enums)
        )
    assert res.block is not None
    h = header_of(res.block.text)
    # a firing alert from another day is not "on 12-04" (without dates it is always listed)
    assert h["qatorlar"] == 0 and h["to_date"] == "2026-12-04"


async def test_a_period_before_the_data_is_no_data_not_zero(engine: AsyncEngine) -> None:
    await seed(engine)  # the first alert is on 2026-12-05
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        assert ctx.enums.data_start == date(2026, 12, 5)
        args = T.validate_args(
            "list_incidents", {"from_date": "2025-12-01", "to_date": "2025-12-31"}, ctx.enums
        )
        with pytest.raises(T.OutsideData, match="ma'lumot yo'q: tizim ma'lumotlari 2026-12-05"):
            await T.run_tool(ctx, "list_incidents", args)
        ok = T.validate_args("list_incidents", {"from_date": "2026-12-01"}, ctx.enums)
        assert (await T.run_tool(ctx, "list_incidents", ok)).block is not None  # overlaps: fine


async def test_list_actions_counts_with_granted_columns_only(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    tick = await match_alerts(engine, settings_for(), NOW + timedelta(seconds=60))
    assert tick.created >= 1
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=10_000, now=NOW + timedelta(minutes=5))
        args = T.validate_args(
            "list_actions", {"playbook_key": "kill_cpu_hog", "to_date": str(DAY)}, ctx.enums
        )
        res = await T.run_tool(ctx, "list_actions", args)
        none = await T.run_tool(
            ctx,
            "list_actions",
            T.validate_args("list_actions", {"status": "failed"}, ctx.enums),
        )
    assert res.block is not None and none.block is not None
    h = header_of(res.block.text)
    assert h["qatorlar"] == 1
    row = dict(zip(h["ustunlar"].split("|"), res.block.text.split("\n")[2].split("|"), strict=True))
    assert (row["playbook"], row["xavf"], row["holat"]) == (
        "kill_cpu_hog",
        "L3",
        "pending_approval",
    )
    assert header_of(none.block.text)["qatorlar"] == 0
    for bad in ({"status": "exploded"}, {"playbook_key": "rm_rf"}, {"output": "x"}):
        with pytest.raises((ValidationError, ValueError)):
            T.validate_args("list_actions", bad, ctx.enums)


# --------------------------------------------------------------------- A1: unasked filter


def test_filter_is_unasked_only_without_its_words() -> None:
    a = T.ListAlerts.model_construct(state="firing")
    i = T.ListIncidents.model_construct(status="open")
    assert unasked_filter("list_alerts", a, "Oxirgi 24 soatda qaysi alertlar bo'ldi?") == (
        "state",
        "firing",
    )
    assert unasked_filter("list_alerts", a, "Hozir qaysi alertlar yonib turibdi?") is None
    assert unasked_filter("list_incidents", i, "Eng so'nggi insident nima sababdan bo'ldi?") == (
        "status",
        "open",
    )
    assert unasked_filter("list_incidents", i, "Ochiq insidentlar bormi?") is None
    r = T.ListIncidents.model_construct(status="resolved")
    assert unasked_filter("list_incidents", r, "Kecha hal qilingan insidentlar.") is None
    assert unasked_filter("list_incidents", r, "Kecha halʻ boʻlgan insidentlar.") == (
        "status",
        "resolved",
    )  # "halʻ" is not "hal bo'l": only listed words count
    assert unasked_filter("list_incidents", T.ListIncidents.model_construct(), "x") is None
    assert unasked_filter("get_server_status", a, "x") is None


async def test_unasked_filter_with_no_rows_is_read_again_without_it(engine: AsyncEngine) -> None:
    s = await seed(engine)
    await incidents_on_days(engine, s.web, [1])  # only RESOLVED incidents besides the open ones
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE incidents SET status = 'resolved'"))
    events: list[Event] = []
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        orch = Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, events.append)
        orch.question = "Eng so'nggi insident nima sababdan bo'ldi?"
        first = T.validate_args("list_incidents", {"status": "open"}, ctx.enums)
        res = await T.run_tool(ctx, "list_incidents", first)
        assert res.block is not None and res.block.rows_total == 0
        seen = {await T.canonical_call(ctx, "list_incidents", first): res.block.block_id}
        filt = unasked_filter("list_incidents", first, orch.question)
        assert filt == ("status", "open")
        retry = await orch._retry_without(1, "list_incidents", first, filt, "d1", seen)
        assert retry is not None and "d2" in retry
        # the same retry twice is never run (it is in `seen` now)
        assert await orch._retry_without(1, "list_incidents", first, filt, "d1", seen) is None
    assert [b.rows_total for b in ctx.blocks] == [0, 3]
    (step,) = orch.steps
    assert "status" not in step.args
    assert step.note.startswith("auto_retry_without_filter status=open")
    (ev,) = events
    assert ev.kind == "step" and ev.data["auto"] and "status=open" in ev.data["label"]
    out = orch._final("answer", {"answer": "3 ta insident.", "citations": ["d2"],
                                 "insufficient_data": False})  # fmt: skip
    assert "`status=open` filtri bilan 0 qator" in out.answer and "d2 filtrsiz" in out.answer
    assert {"flag": "unasked_filter_retry"} in out.flags


# --------------------------------------------------------------------- A2: evidence


def _orch(ctx: T.ToolContext) -> Orchestrator:
    return Orchestrator(get_settings(), LlmClient("http://127.0.0.1:9"), ctx, lambda _: None)


async def test_hypothesis_needs_evidence_from_this_questions_blocks(engine: AsyncEngine) -> None:
    await seed(engine)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        await T.run_tool(ctx, "list_alerts", T.validate_args("list_alerts", {}, ctx.enums))
    orch = _orch(ctx)
    args = {
        "answer": "CPU yuklanishi yuqori.",
        "citations": [],
        "insufficient_data": False,
        "hypotheses": [
            {"cause_class": "cpu_saturation", "confidence": "high",
             "evidence": [{"block": "d1", "fact": "cpu_high 97.2"}]},
            {"cause_class": "memory_pressure", "confidence": "low",
             "evidence": [{"block": "d7", "fact": "mem 99"}]},
        ],
        "missing_data": [],
    }  # fmt: skip
    out = orch._final("explain", args)
    assert out.status == "ok"
    assert [h["cause_class"] for h in out.hypotheses or []] == ["cpu_saturation"]
    assert out.missing_data == [f"{NO_EVIDENCE} (memory_pressure)"]
    assert {"flag": "hypothesis_without_evidence", "causes": ["memory_pressure"]} in out.flags
    assert out.citations == ["d1"]  # evidence blocks are citations
    assert not out.insufficient_data
    # nothing left -> insufficient data, never a confident made-up cause
    only_bad = {**args, "hypotheses": args["hypotheses"][1:]}
    out2 = orch._final("explain", only_bad)
    assert out2.hypotheses == [] and out2.insufficient_data
    # evidence is required by the schema itself
    no_ev = {**args, "hypotheses": [{"cause_class": "network", "confidence": "low",
                                      "evidence": []}]}  # fmt: skip
    assert orch._final("explain", no_ev).flags == [{"flag": "invalid_final"}]


# --------------------------------------------------------------------- A4, A6, postcheck


def test_done_payload_keeps_tool_arguments() -> None:
    out = Outcome("ok", "x.")
    out.steps = [StepRecord(1, "list_actions", {"to_date": "2026-12-04"}, "ok", block_id="d1")]
    p = Prepared(None, get_settings(), OPERATOR, None, None, "q", None, 0.0)  # type: ignore[arg-type]
    (step,) = done_payload(p, None, out)["steps"]
    assert step["args"] == {"to_date": "2026-12-04"} and step["tool"] == "list_actions"


def test_numbers_from_the_question_are_not_unverified() -> None:
    c = check("2026-12-04 kuni 3 ta insident.", ["d1"], {"d1"}, ['{"qatorlar":3}'],
              question="2026-12-04 kuni nechta insident?")  # fmt: skip
    assert c.flags == []
    assert check("2026-12-04 kuni 3 ta.", ["d1"], {"d1"}, ['{"qatorlar":3}']).flags != []


# --------------------------------------------------------------------- A5


async def test_accept_returns_the_existing_action_and_the_decide_path(engine: AsyncEngine) -> None:
    await seed(engine)
    await playbooks(engine)
    await propose(engine)
    t1 = NOW + timedelta(seconds=60)
    await match_alerts(engine, settings_for(), t1)  # the responder created the L3 action first
    (p,) = await proposal_rows(engine)
    res = await proposals.accept(engine, settings_for(), t1, p.id, OPERATOR)
    async with engine.connect() as conn:
        act = (await conn.execute(text("SELECT id, status, risk_level FROM actions"))).one()
    assert (res.outcome, res.action_id, res.action_status, res.risk_level) == (
        "already_exists",
        act.id,
        act.status,
        act.risk_level,
    )
    assert act.status == "pending_approval"
    assert res.note is not None and "decide()" in res.note and str(act.id) in res.note
    assert proposals.accepted_note(act.id, "succeeded") is None
    async with engine.connect() as conn:
        audited = await conn.scalar(
            text(
                "SELECT details->>'risk' FROM audit_logs "
                "WHERE action = 'assistant.proposal.accepted'"
            )
        )
    assert audited == act.risk_level  # the audit names the action's own risk, as the answer does
