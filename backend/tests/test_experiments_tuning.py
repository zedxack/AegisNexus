"""Stage 8 tuning tool: grid, parameter application, the pre-registered selection rule and the
guard that keeps the test set (baseline) out of the replay. Run data here is hand-made and only
exercises the maths; it is not a measurement."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.adaptive.config import CusumDetector, EwmaDetector, FlappingDetector, load_config
from app.analyzer.adaptive.replay import ReplayAlert
from app.experiments import matching as m
from app.experiments import tuning as t
from app.experiments.report import RunData

ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 12, 1, 6, 0, 0, tzinfo=UTC)
TOL = timedelta(seconds=60)


def row(p: t.Params, det: int, fp: int, alerts: int, hours: float = 2.0) -> t.Row:
    return t.Row(p, det, 12, {}, fp, hours, alerts)


def test_grid_is_the_preregistered_243_with_initial_inside() -> None:
    g = t.grid()
    assert len(g) == 243 == len(set(g))
    assert t.INITIAL in g
    assert {p.k for p in g} == {3.0, 4.0, 5.0}
    assert {p.h for p in g} == {6.0, 8.0, 12.0}


def test_apply_params_scales_sigma_and_touches_only_tuned_fields() -> None:
    base = load_config(ROOT / "deploy" / "rules" / "adaptive.yml")
    p = t.Params(k=5.0, alpha=0.03, for_seconds=120, sigma_scale=2.0, h=6.0)
    out = t.apply_params(base, p)
    for old, new in zip(base.detectors, out.detectors, strict=True):
        assert old.key == new.key
        if isinstance(old, EwmaDetector):
            assert isinstance(new, EwmaDetector)
            assert (new.k, new.alpha, new.for_seconds) == (5.0, 0.03, 120)
            assert new.min_sigma == old.min_sigma * 2
            assert (new.min_value, new.min_delta, new.warmup_samples, new.seasonality) == (
                old.min_value, old.min_delta, old.warmup_samples, old.seasonality,
            )  # fmt: skip
        elif isinstance(old, CusumDetector):
            assert isinstance(new, CusumDetector)
            assert new.h == 6.0 and new.min_sigma == old.min_sigma * 2
            assert (new.alpha_slow, new.allowance, new.for_seconds) == (
                old.alpha_slow, old.allowance, old.for_seconds,
            )  # fmt: skip
        else:
            assert isinstance(old, FlappingDetector) and old == new
    for q in t.grid():  # every grid point yields a valid config
        t.apply_params(base, q)


def test_merged_hours_counts_overlapping_windows_once() -> None:
    hi = T0 + timedelta(hours=1)
    wins = [
        (T0, T0 + timedelta(minutes=20)),
        (T0 + timedelta(minutes=10), T0 + timedelta(minutes=30)),
    ]
    assert t.merged_hours(T0, hi, wins) == pytest.approx(0.5)
    assert t.merged_hours(T0, hi, []) == pytest.approx(1.0)
    assert t.merged_hours(T0, hi, [(T0 - timedelta(hours=1), hi + timedelta(hours=1))]) == 0.0


def _inj(kind: str, node: str, at: int, dur: int = 300, subtle: bool = True) -> m.Injection:
    start = T0 + timedelta(seconds=at)
    return m.Injection(uuid.uuid4(), f"{kind}_{node}", 1, node, kind, subtle, start,
                       start + timedelta(seconds=dur), dur)  # fmt: skip


def _data(injs: list[m.Injection]) -> RunData:
    return RunData(uuid.uuid4(), "tuning", "detection", "completed", {}, T0,
                   T0 + timedelta(hours=1), injs, [], [], [], TOL)  # fmt: skip


def _alert(host: str, at: int, rule: str = "cpu_anomaly") -> ReplayAlert:
    return ReplayAlert(rule, host, "", "cpu.percent", T0 + timedelta(seconds=at), None)


def test_evaluate_matches_with_stage7_rules_and_counts_clean_hours() -> None:
    d = _data([_inj("cpu-sustained", "web-01", 600), _inj("none", "db-01", 1500, subtle=False)])
    alerts = [
        _alert("web-01", 700),  # inside the fault window, same node -> detection
        _alert("db-01", 700),  # other node during that fault -> FP
        _alert("db-01", 1600),  # inside the negative scenario -> FP
        _alert("web-01", 599),  # a hair BEFORE the injection -> FP, not a detection
    ]
    r = t.evaluate(t.INITIAL, alerts, d)
    assert (r.subtle_detected, r.subtle_total, r.fp, r.alerts_total) == (1, 1, 3, 4)
    assert r.by_kind == {"cpu-sustained": (1, 1)}
    # clean time = 1 h minus the fault window (300 s + 60 s tolerance); negatives stay clean
    assert r.clean_hours == pytest.approx((3600 - 360) / 3600)


def test_select_follows_the_preregistered_order() -> None:
    a = t.Params(3, 0.01, 60, 1, 12)  # 1 change vs initial
    b = t.Params(5, 0.03, 30, 1, 12)  # 3 changes
    c = t.Params(3, 0.01, 60, 1, 8)  # 2 changes
    over = t.Params(3, 0.03, 120, 2, 6)  # best recall but over the FP budget
    rows = [
        row(over, det=11, fp=5, alerts=20),  # 2.5 FP/h > 0.5
        row(a, det=8, fp=1, alerts=10),  # 0.5 FP/h: within (<=)
        row(b, det=8, fp=0, alerts=10),
        row(c, det=8, fp=0, alerts=12),
        row(t.INITIAL, det=7, fp=0, alerts=3),
    ]
    sel = t.select(rows)
    assert not sel.fallback and sel.feasible == 4
    # recall 8 wins over 7; alerts 10 beats 12; then fewer changed params: a (1) beats b (3)
    assert sel.chosen.params == a
    assert [r.params for r in sel.ranked][:3] == [a, b, c]


def test_select_final_tiebreak_is_the_smallest_tuple() -> None:
    x = t.Params(3, 0.01, 60, 1, 12)
    y = t.Params(5, 0.01, 60, 1, 12)  # both differ from INITIAL in exactly one parameter
    assert t.select([row(y, 5, 0, 4), row(x, 5, 0, 4)]).chosen.params == x


def test_select_fallback_when_nothing_is_within_budget() -> None:
    a = t.Params(3, 0.01, 60, 1, 12)
    b = t.Params(4, 0.01, 30, 1, 12)
    sel = t.select([row(a, det=9, fp=4, alerts=13), row(b, det=2, fp=2, alerts=4)])
    assert sel.fallback and sel.feasible == 0
    assert sel.chosen.params == b  # lowest FP/h first, recall only afterwards


def test_outputs_list_every_configuration(tmp_path: Path) -> None:
    rows = [row(p, det=i % 5, fp=i % 3, alerts=i % 7 + 2) for i, p in enumerate(t.grid())]
    sel = t.select(rows)
    t.write_csv(rows, tmp_path / "g.csv", sel.chosen.params)
    lines = (tmp_path / "g.csv").read_text().strip().splitlines()
    assert len(lines) == 244 and sum(line.endswith(",1") for line in lines[1:]) == 1
    md = t.markdown_table(rows, sel.chosen.params)
    assert md.count("\n| ") == 243 and md.count("tanlangan") == 1  # bad configurations included


async def _run(engine: AsyncEngine, name: str, start: datetime, end: datetime) -> uuid.UUID:
    async with engine.begin() as conn:
        return (
            await conn.execute(
                text(
                    "INSERT INTO experiment_runs (name, mode, plan_sha256, config, started_at, "
                    "finished_at, status) VALUES (:n, 'detection', 'x', CAST(:c AS jsonb), :a, "
                    ":b, 'completed') RETURNING id"
                ),
                {"n": name, "c": json.dumps({}), "a": start, "b": end},
            )
        ).scalar_one()


async def test_guard_refuses_other_plans_and_overlap_with_the_test_set(engine: AsyncEngine) -> None:
    base = datetime(2030, 1, 1, tzinfo=UTC)
    tuning_id = await _run(engine, "tuning", base + timedelta(hours=1), base + timedelta(hours=4))
    from app.experiments.report import load_run

    d = await load_run(engine, tuning_id)
    soak = base
    await t.assert_window_is_tuning_only(engine, tuning_id, d, soak)  # clean window: fine

    with pytest.raises(ValueError, match="soak start must be before"):
        await t.assert_window_is_tuning_only(engine, tuning_id, d, base + timedelta(hours=2))

    bl = await _run(engine, "baseline", base - timedelta(hours=2), base + timedelta(minutes=30))
    with pytest.raises(ValueError, match="overlaps other experiment run"):
        await t.assert_window_is_tuning_only(engine, tuning_id, d, soak)

    d_base = await load_run(engine, bl)
    with pytest.raises(ValueError, match="only 'tuning' may be replayed"):
        await t.assert_window_is_tuning_only(engine, bl, d_base, base - timedelta(hours=9))
