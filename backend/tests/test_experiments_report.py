"""Report on a SYNTHETIC run (made-up alerts, hand-computed expectations). Not a measurement."""

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.experiments import charts, report
from tests.experiments_helpers import add_alert, add_injection, add_run, make_playbook
from tests.helpers import make_server

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def at(sec: float) -> datetime:
    return T0 + timedelta(seconds=sec)


async def build_synthetic(engine: AsyncEngine):  # type: ignore[no-untyped-def]
    async with engine.begin() as conn:
        web = await make_server(conn, "web-01")
        db = await make_server(conn, "db-01")
        file = await make_server(conn, "file-01")
        pb = await make_playbook(conn)
        pb2 = await make_playbook(conn, "pb2")
        pb3 = await make_playbook(conn, "pb3")
        cfg = {"plan_name": "synthetic", "plan_sha256": "x", "tolerance_seconds": 60, "seed": 3,
               "synthetic": True, "load_profile": "normal", "repeat": 2}  # fmt: skip
        run = await add_run(conn, at(0), at(3600), cfg)
        await add_injection(
            conn,
            run,
            1,
            "web_cpu",
            1,
            "web-01",
            "cpu",
            at(100),
            at(250),
            150,
            expected=["cpu_high"],
        )
        await add_injection(
            conn,
            run,
            2,
            "web_cpu",
            2,
            "web-01",
            "cpu",
            at(500),
            at(650),
            150,
            expected=["cpu_high"],
        )
        await add_injection(
            conn, run, 3, "db_leak", 1, "db-01", "mem-leak", at(900), at(1200), 300, subtle=True
        )
        await add_injection(conn, run, 4, "file_neg", 1, "file-01", "none", at(1300), at(1600), 300)
        await add_injection(
            conn, run, 5, "web_cpu", 3, "db-01", "cpu", at(2500), at(2600), 100, status="aborted"
        )
        a1 = await add_alert(conn, web, at(175), at(240))  # MTTD 75, resolved before 250 -> auto
        await add_alert(conn, web, at(590), at(700))  # MTTD 90, resolved after 650 -> not auto
        await add_alert(
            conn, file, at(1400), at(1450), rule="disk_warn"
        )  # FP inside negative window
        await add_alert(conn, db, at(2000), at(2100), rule="mem_high")  # FP, unrelated
        await add_alert(conn, db, at(2550), None)  # inside the aborted window: excluded
        await conn.execute(
            text(
                "INSERT INTO actions (playbook_id, server_id, alert_id, status, phase, finished_at, post_check_passed, steps) "
                "VALUES (:p, :s, :a, 'succeeded', 'done', :f, true, '[{\"type\": \"service.restart\"}]'::jsonb)"
            ),
            {"p": pb, "s": web, "a": a1, "f": at(200)},
        )
        await conn.execute(
            text("INSERT INTO actions (playbook_id, server_id, alert_id, status, phase, finished_at, reason, steps) "
                 "VALUES (:p, :s, :a, 'skipped', 'done', now(), 'cooldown', '[{\"type\": \"service.restart\"}]'::jsonb)"), {"p": pb2, "s": web, "a": a1},
        )  # fmt: skip
        await conn.execute(  # diagnostics-only playbook: must NOT count as a remediation attempt
            text(
                "INSERT INTO actions (playbook_id, server_id, alert_id, status, phase, finished_at, steps) "
                "VALUES (:p, :s, :a, 'succeeded', 'done', now(), '[{\"type\": \"diagnostics.collect\"}]'::jsonb)"
            ),
            {"p": pb3, "s": web, "a": a1},
        )
    return run


async def test_report_numbers_csv_markdown_charts(engine: AsyncEngine, tmp_path: Path) -> None:
    run_id = await build_synthetic(engine)
    data = await report.load_run(engine, run_id)
    rep = report.build_report(data)
    o = rep.overall

    assert (o["faults"], o["detected"]) == (3, 2)
    assert o["recall"] == pytest.approx(2 / 3)
    assert o["recall_obvious"] == (2, 2) and o["recall_subtle"] == (0, 1)
    assert o["mttd"].mean == 82.5 and o["mttd"].median == 82.5 and o["mttd"].n == 2
    assert (o["alerts_total"], o["alerts_tp"], o["alerts_fp"]) == (4, 2, 2)
    assert o["precision"] == 0.5
    assert o["excluded_alerts"] == 1 and o["aborted"] == 1
    assert o["run_hours"] == pytest.approx(
        3440 / 3600
    )  # 3600 s minus the aborted window 2500..2600 + 60 s tolerance = 160 s
    assert o["fp_per_hour"] == pytest.approx(2 / (3440 / 3600))
    assert o["fp_neg"] == 1 and o["neg_hours"] == pytest.approx(300 / 3600)
    assert o["auto_resolved"] == 1 and o["detected_faults"] == 2
    assert o["mttr"].mean == 140.0  # (240 - 100)
    assert o["actions_executed"] == 1 and o["skipped"] == {"cooldown": 1}
    web = next(s for s in rep.scenarios if s.key == "web_cpu")
    assert (web.n, web.detected, web.rule_hits) == (2, 2, 2)  # the aborted row is not counted

    out = tmp_path / "res"
    out.mkdir()
    report.write_csv(rep, out / "results.csv")
    made = await charts.render_all(engine, rep, out)
    report.write_markdown(rep, out / "summary.md", made)

    rows = list(csv.DictReader((out / "results.csv").open()))
    assert sum(r["row_type"] == "injection" for r in rows) == 4
    assert sum(r["row_type"] == "false_positive" for r in rows) == 2
    first = next(r for r in rows if r["scenario_key"] == "web_cpu" and r["repetition"] == "1")
    assert (
        first["mttd_s"] == "75.000"
        and first["auto_resolved"] == "1"
        and first["mttr_s"] == "140.000"
    )
    md = (out / "summary.md").read_text()
    assert "SINTETIK" in md and "Recall" in md and "`web_cpu`" in md
    assert made == ["detection_rate.png", "mttd_distribution.png", "timeline_example.png"]
    for name in made:
        assert (out / name).stat().st_size > 2000


async def test_report_detector_filter(engine: AsyncEngine) -> None:
    run_id = await build_synthetic(engine)
    data = await report.load_run(engine, run_id, detector="ml")  # no ml alerts exist
    rep = report.build_report(data)
    assert rep.overall["detected"] == 0 and rep.overall["alerts_total"] == 0
