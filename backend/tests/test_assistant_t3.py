"""ADR 0011 T3: an alert's observed value, threshold and expected level are named columns side by
side in every row, each with its own unit. The observed failure: three alerts shared one observed
value, which moved to the block header, and the model reported the thresholds as values."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.adaptive.config import load_config
from app.assistant import facts, postcheck
from app.assistant import tools as T
from tests.assistant_helpers import NOW, ro_conn, seed, tool_ctx
from tests.test_assistant_t2 import _orch

ADAPTIVE_YML = Path(__file__).resolve().parents[2] / "deploy" / "rules" / "adaptive.yml"


@pytest.mark.parametrize(
    ("metric", "detector", "observed", "threshold", "message", "want"),
    [
        ("mem.percent", "static", 92.97, 90, "m", ("93%", "90%", None)),
        ("mem.percent", "adaptive", 92.97, 15.11, "93% (kutilgan 11%, chegara 15%)",
         ("93%", "15.1%", "11%")),
        # a drift detector's threshold is a score, not a percentage
        ("mem.percent", "adaptive", 92.99, 12, "93% (odatiy daraja 11%)",
         ("93%", "12 ball", "11%")),
        ("heartbeat", "static", 698.4, 60, "m", ("698.4 s", "60 s", None)),
        ("disk.used_percent", "forecast", 1140, 3600, "m", ("1140 s", "3600 s", None)),
        ("cpu.percent", "ml", 0.71, 0.62, "m", ("0.7 ball", "0.6 ball", None)),
        ("service.up", "static", 0, 0, "m", ("ishlamayapti", None, None)),
        ("service.up", "adaptive", 4, 4, "m", ("4 marta", "4 marta", None)),
    ],
)  # fmt: skip
def test_values_carry_their_own_unit(
    metric: str, detector: str, observed: float, threshold: float, message: str, want: Any
) -> None:
    assert T.alert_values(metric, detector, observed, threshold, message) == want


def test_the_shipped_adaptive_messages_give_the_expected_level_and_unit() -> None:
    """`kutilgan` and the drift unit are read from the message templates: keep them readable."""
    seen = {}
    for d in load_config(ADAPTIVE_YML).detectors:
        message = d.message_uz.format(
            server="s", label="l", value=93.0, baseline=11.0, threshold=15.0, for_seconds=60
        )
        seen[d.key] = T.alert_values(d.metric, "adaptive", 93.0, 15.0, message)
    for key in ("cpu_anomaly", "mem_anomaly", "disk_anomaly"):
        assert seen[key] == ("93%", "15%", "11%"), key
    assert seen["mem_drift"] == ("93%", "15 ball", "11%")


async def _memory_alerts(engine: AsyncEngine, server: UUID, incident: UUID) -> None:
    rows = [
        ("mem_anomaly", "adaptive", 15.1, "93% (kutilgan 11%, chegara 15%)"),
        ("mem_drift", "adaptive", 12.0, "93% (odatiy daraja 11%)"),
        ("mem_high", "static", 90.0, "93% (> 90%)"),
    ]
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM alerts WHERE server_id = :s"), {"s": server})
        for rule, detector, threshold, message in rows:
            await conn.execute(
                text(
                    "INSERT INTO alerts (server_id, rule_key, metric, label, severity, detector, "
                    "state, message, observed_value, threshold_value, fingerprint, started_at, "
                    "incident_id) VALUES (:s, :r, 'mem.percent', '', 'warning', :d, 'firing', :m, "
                    "93, :t, md5(random()::text), :at, :i)"
                ),
                {"s": server, "r": rule, "d": detector, "m": message, "t": threshold,
                 "at": NOW, "i": incident},
            )  # fmt: skip


def _alert_rows(block: str) -> dict[str, dict[str, str]]:
    """rule -> {column: cell} for the alert rows of a block of any of the four tools."""
    lines = block.split("\n")
    header = json.loads(lines[1])
    columns = header["ustunlar"]
    typed = "A|" in columns
    if typed:
        columns = columns.split("A|")[1].split(";")[0].split(" (")[0]
        columns = "A|" + columns
    names = columns.split("|")
    out = {}
    for line in lines[2:-1]:
        cells = line.split("|")
        if typed and cells[0] != "A":
            continue
        row = dict(zip(names, cells, strict=True))
        out[row["qoida"]] = row
    return out


async def test_every_alert_row_keeps_value_threshold_and_expected(engine: AsyncEngine) -> None:
    s = await seed(engine)
    await _memory_alerts(engine, s.web, s.incident_web)
    ref = T.ref("i", s.incident_web)
    calls: list[tuple[str, dict[str, Any]]] = [
        ("list_alerts", {"hostname": "web-01"}),
        ("get_server_status", {"hostname": "web-01"}),
        ("get_incident", {"incident_id": ref}),
    ]
    blocks = []
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000)
        for tool, args in calls:
            res = await T.run_tool(ctx, tool, T.validate_args(tool, args, ctx.enums))
            assert res.block is not None
            blocks.append(res.block.text)
        got = await facts.skeleton(ctx, facts.Spec("postmortem", incident=ref))
        assert got is not None
        blocks.append(got[0].text)
    for block in blocks:
        header = json.loads(block.split("\n")[1])
        assert "qiymat" not in header.get("hammasida", {}), block
        rows = _alert_rows(block)
        assert {r: (c["qiymat"], c["chegara"], c["kutilgan"]) for r, c in rows.items()} == {
            "mem_anomaly": ("93%", "15.1%", "11%"),
            "mem_drift": ("93%", "12 ball", "11%"),
            "mem_high": ("93%", "90%", "-"),
        }, block


def _block(columns: str, *rows: str, **common: str) -> str:
    header = {"tool": "list_alerts", "ustunlar": columns} | (
        {"hammasida": common} if common else {}
    )
    return "\n".join(['<data id="d1">', json.dumps(header), *rows, "</data>"])


MEMORY = _block(
    "id|qoida|qiymat|chegara|kutilgan",
    "a1|mem_high|93%|90%|-",
    "a2|mem_anomaly|93%|15.1%|11%",
    "a3|mem_drift|93%|12 ball|11%",
)


@pytest.mark.parametrize(
    ("answer", "wrong"),
    [
        # the observed answer (docs/thesis/11-assistant/00-observed-threshold-as-value.png)
        ("3 ta alert bor: mem_high (93%), mem_anomaly (15.1%) va mem_drift (12%).",
         ["15.1 (mem_anomaly)", "12 (mem_drift)"]),
        ("mem_anomaly: 15%.", ["15 (mem_anomaly)"]),  # rounded
        ("mem_high — 90%.", ["90 (mem_high)"]),
        ("Xotira 15.1% (mem_anomaly) bo'lgan.", ["15.1 (mem_anomaly)"]),
        # right readings and openly named limits
        ("mem_high (93%), mem_anomaly (93%) va mem_drift (93%).", None),
        ("mem_high: 93%, chegara 90%.", None),
        ("mem_anomaly 93% (chegara 15.1%, kutilgan 11%).", None),
        ("mem_high alerti 90% chegarasidan oshgan.", None),
        ("mem_high 90% dan yuqori bo'ldi.", None),
        ("mem_high (93% > 90%).", None),
        ("mem_anomaly kutilgan 11% o'rniga 93% ko'rsatdi.", None),
        ("mem_drift: 12 ta alert.", None),  # a count
        ("mem_high yonmoqda. Yana 90 daqiqa kuzatamiz.", None),  # another sentence
        ("cpu_high 90%.", None),  # not among the rows
        # review: counts, dates, durations and repeats are not readings
        ("mem_drift: 12 ta.", None),
        ("mem_drift — 12 ta, mem_high — 3 ta", None),
        ("mem_drift: 12 tasi hal bo'lgan.", None),
        ("mem_drift 12-dekabr kuni yongan.", None),
        ("mem_drift 12 daqiqa davom etdi.", None),
        ("mem_drift 12 marta yongan.", None),
        ("mem_high 90 soniyadan keyin hal bo'ldi.", None),
        # review: limits that are openly called limits
        ("Chegaralar: mem_high 90%, mem_anomaly 15.1%, mem_drift 12 ball.", None),
        ("mem_anomaly chegaralari 90% va 15.1%.", None),
        ("mem_high 90% dan ortiq bo'lganda yonadi.", None),
        ("mem_high: 93% / 90% (chegara).", None),
        ("Chegara qiymati bu qoidada 90% (mem_high).", None),
        # review: the name in backticks
        ("Xotira 12% (`mem_drift`) bo'lgan.", ["12 (mem_drift)"]),
    ],
)  # fmt: skip
def test_threshold_said_as_value_is_flagged(answer: str, wrong: list[str] | None) -> None:
    got = postcheck.value_threshold_confusion(answer, [MEMORY])
    assert (got or {}).get("values") == wrong


def test_alert_rows_are_read_from_every_block_shape() -> None:
    typed = _block(
        "I|id|host; A|id|qoida|qiymat|chegara|boshlandi (yonib turgan alertlar); X|playbook",
        "I|i1|web-01",
        "A|a1|mem_drift|93%|12 ball|12:00:00",
        "X|kill_mem_hog",
    )
    shared = _block("id|qiymat|chegara", "a1|93%|90%", "a2|94%|90%", qoida="mem_high")
    for block, answer in ((typed, "mem_drift 12%"), (shared, "mem_high 90%")):
        assert postcheck.value_threshold_confusion(answer, [block]) is not None, block


async def test_the_flag_is_attached_to_a_final_answer(engine: AsyncEngine) -> None:
    """The wiring: the real tool block through the orchestrator's final-answer path."""
    s = await seed(engine)
    await _memory_alerts(engine, s.web, s.incident_web)
    async with ro_conn() as ro:
        ctx = await tool_ctx(ro, budget=4000)
        await T.run_tool(ctx, "list_alerts", T.validate_args("list_alerts", {}, ctx.enums))
    orch = _orch(ctx)

    def flags(answer: str) -> list[str]:
        out = orch._final(
            "answer", {"answer": answer, "citations": ["d1"], "insufficient_data": False}
        )
        return [f["flag"] for f in out.flags]

    assert "value_threshold_confusion" in flags("web-01 da mem_drift (12%) yonmoqda.")
    assert "value_threshold_confusion" not in flags("web-01 da mem_drift (93%) yonmoqda.")
