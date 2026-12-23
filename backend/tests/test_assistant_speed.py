import re
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.assistant import facts, first_read, tools
from app.assistant.prompts import PROMPT_CANARY, step_schema, system_prompt
from app.core.config import get_settings
from tests.assistant_helpers import NOW, ro_conn, seed, tool_ctx


@pytest.mark.parametrize(
    ("question", "hosts", "expected"),
    [
        ("Qaysi serverlar onlayn?", [], ("get_server_status", {"online_only": True})),
        ("Ochiq insidentlar nechta?", [], ("list_incidents", {"include_rows": False})),
        ("So‘nggi insidentning sababi qanday?", [], ("get_incident", {"latest_cause": True})),
        (
            "web-01 serverining holati qanday?",
            ["web-01"],
            ("get_server_status", {"hostname": "web-01"}),
        ),
        (
            "web-01 da oxirgi 12 daqiqada RAM bandligi qancha?",
            ["web-01"],
            (
                "get_metric_summary",
                {"hostname": "web-01", "metric": "mem.percent", "window_minutes": 12},
            ),
        ),
        (
            "web-01 ning / diski necha foiz band?",
            ["web-01"],
            (
                "get_metric_summary",
                {"hostname": "web-01", "metric": "disk.used_percent", "window_minutes": 60},
            ),
        ),
        ("file-01 onlaynmi?", ["file-01"], ("get_server_status", {"hostname": "file-01"})),
        ("db-01 da nima muammo bor?", ["db-01"], ("get_server_status", {"hostname": "db-01"})),
        (
            "web-01 nega sekin ishlayapti?",
            ["web-01"],
            ("get_server_status", {"hostname": "web-01"}),
        ),
        ("web-01 nega kecha sekin ishladi?", ["web-01"], None),
        ("web-01 da nega alertlar ko'p?", ["web-01"], None),
        ("web-01 nega sekin va diski qancha?", ["web-01"], None),
        ("web-01 nega sekin, tuzatib ber", ["web-01"], None),
        ("web-01 nima uchun kerak?", ["web-01"], None),
        (
            "Insident sababini tushuntir: web-01",
            ["web-01"],
            ("get_incident", {"latest_cause": True, "hostname": "web-01"}),
        ),
        (
            "web-01 protsessori hozir necha foiz band?",
            ["web-01"],
            (
                "get_metric_summary",
                {"hostname": "web-01", "metric": "cpu.percent", "window_minutes": 15},
            ),
        ),
        ("Qaysi serverlar onlayn, keyin ularni qayta ishga tushir?", [], None),
        ("web-01 va db-01 holati nima?", ["web-01", "db-01"], None),
        ("db-01 da oxirgi 45 daqiqada RAM bandligi qancha?", [], None),
        ("Kecha ochiq insidentlar nechta?", [], None),
    ],  # fmt: skip
)
def test_code_first_read_only_matches_whole_unambiguous_questions(
    question: str, hosts: list[str], expected: tuple[str, dict[str, Any]] | None
) -> None:
    assert first_read.plan(question, hosts) == expected


def test_daily_status_does_not_capture_host_or_action_qualifiers() -> None:
    spec = facts.detect("Bugungi umumiy vaziyat qanday?", ("web-01",), NOW)
    assert spec is not None and spec.kind == "brief" and spec.day == NOW.date()
    assert facts.detect("Bugungi holat nima, keyin uni o‘zgartir", ("web-01",), NOW) is None


def test_prompt_cache_prefix_ignores_enrolment_but_grammar_keeps_allowlist() -> None:
    s = get_settings()
    before = tools.Enums(("web-01",), ("cpu.percent",), ("restart_web",))
    after = tools.Enums(("db-01",), ("mem.percent",), ("restart_db",))
    assert system_prompt(s, before) == system_prompt(s, after)
    assert PROMPT_CANARY in system_prompt(s, before)
    assert step_schema(before, allow_tools=True) != step_schema(after, allow_tools=True)
    with pytest.raises(ValueError):
        tools.validate_args("get_server_status", {"online_only": True}, before)
    with pytest.raises(ValueError):
        tools.validate_args("get_incident", {"latest_cause": True}, before)


def test_compact_final_schemas_preserve_evidence_and_citation_constraints() -> None:
    enums = tools.Enums(("web-01",), ("cpu.percent",), (), knowledge=True)
    (answer,) = step_schema(enums, allow_tools=True, short_final="answer")["anyOf"]
    assert answer["properties"]["tool"] == {"const": "answer"}
    answer_args = answer["properties"]["args"]["properties"]
    assert re.fullmatch(answer_args["answer"]["pattern"], "CPU yuklanishi 15%.")
    assert not re.fullmatch(answer_args["answer"]["pattern"], 'U "15%" dedi.')
    (explain,) = step_schema(enums, allow_tools=False, short_final="explain")["anyOf"]
    explanation = explain["properties"]["args"]["properties"]
    assert re.fullmatch(explanation["answer"]["pattern"], "Sabab CPU yuklanishi.")
    # Digits are allowed: a ban also forbids "web-01". The post-check flags an invented value.
    assert re.fullmatch(explanation["answer"]["pattern"], "web-01 da CPU 97.2% band.")
    assert not re.fullmatch(explanation["answer"]["pattern"], "a" * 141 + ".")
    evidence = explanation["hypotheses"]["items"]["properties"]["evidence"]
    assert evidence["minItems"] == evidence["maxItems"] == 1
    assert evidence["items"]["required"] == ["block", "fact"]


async def test_online_inventory_uses_read_role_and_normal_block_budget(engine: AsyncEngine) -> None:
    await seed(engine)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE servers SET status = 'online' WHERE hostname = 'web-01'"))
        await conn.execute(text("UPDATE servers SET status = 'offline' WHERE hostname = 'db-01'"))
    async with ro_conn() as conn:
        ctx = await tool_ctx(conn)
        args = tools.validate_args(
            "get_server_status",
            {"online_only": True},
            ctx.enums,
            code_selected=True,
        )
        result = await tools.run_tool(ctx, "get_server_status", args)
    assert result.block is not None
    assert result.block.rows_total == result.block.rows_shown == 1
    assert "web-01" in result.block.text and "db-01" not in result.block.text
    assert ctx.budget_left == 600 - result.block.tokens


async def test_latest_cause_reads_incident_and_alert_facts_without_extra_timeline(
    engine: AsyncEngine,
) -> None:
    seeded = await seed(engine)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE incidents SET detected_at = detected_at - interval '1 minute' WHERE id=:id"
            ),
            {"id": seeded.incident_db},
        )
    async with ro_conn() as conn:
        ctx = await tool_ctx(conn, now=NOW)
        args = tools.validate_args(
            "get_incident",
            {"latest_cause": True},
            ctx.enums,
            code_selected=True,
        )
        result = await tools.run_tool(ctx, "get_incident", args)
    assert result.block is not None
    assert "cpu_high" in result.block.text and "web-01" in result.block.text
    assert "disk_warn" not in result.block.text


async def test_current_open_count_includes_older_incidents(engine: AsyncEngine) -> None:
    seeded = await seed(engine)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE incidents SET detected_at = detected_at - interval '8 days' WHERE id=:id"),
            {"id": seeded.incident_web},
        )
    async with ro_conn() as conn:
        ctx = await tool_ctx(conn, now=NOW)
        args = tools.validate_args(
            "list_incidents",
            {"include_rows": False},
            ctx.enums,
            code_selected=True,
        )
        result = await tools.run_tool(ctx, "list_incidents", args)
    assert result.block is not None and result.block.rows_total == 2


async def test_late_question_with_data_gets_its_final_step(engine: AsyncEngine) -> None:
    from app.assistant.llm import LlmClient
    from app.assistant.orchestrator import FINISH_AT, Orchestrator

    await seed(engine)
    s = get_settings()
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro)
        orch = Orchestrator(s, LlmClient(s.assistant_llm_url), ctx, lambda _: None)
        orch.question = "Nima muammo bor?"
        late = FINISH_AT * s.assistant_timeout_seconds + 1
        orch.t0 -= late
        assert orch._late_final() is None  # nothing to answer from yet
        args = tools.validate_args("list_alerts", {}, ctx.enums)
        assert (await tools.run_tool(ctx, "list_alerts", args)).block
        assert orch._late_final() == "answer"
        orch.question = "Oxirgi alert sababi nima?"
        assert orch._late_final() == "explain"
        orch.question = "web-01 da CPU ni kamaytirish uchun amal taklif qil"
        assert orch._late_final() is None
        orch.question = "Nima muammo bor?"
        orch.t0 += late
        assert orch._late_final() is None
