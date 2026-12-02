"""Pure tests of the phase-2a tuning logic (ADR 0009 section 13)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.analyzer.ml.config import AnomalyConfig
from app.analyzer.ml.replay import quiet_predicate, stream_alerts
from app.experiments import ml_tuning as t

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def arow(p: t.AParams, detected: int, fp: int, hours: float = 4.0) -> t.ARow:
    return t.ARow(p, detected, 12, {}, fp, 0, hours, fp)


def test_grid_sizes_match_the_preregistration() -> None:
    assert len(t.a_grid()) == 27
    assert len(t.f_grid()) == 9
    assert t.AParams(*t.DEFAULT_A) in t.a_grid()
    assert t.FParams(*t.DEFAULT_F) in t.f_grid()


def test_anomaly_selection_max_recall_within_fp_budget() -> None:
    a, b, c = t.AParams(0.99, 30, 0), t.AParams(0.995, 60, 0), t.AParams(0.999, 120, 180)
    rows = [arow(a, 12, 5), arow(b, 9, 2), arow(c, 8, 1)]  # budget 0.5/h * 4 h = 2 FP
    sel, feasible, fallback = t.select_anomaly(rows)
    assert (sel.p, feasible, fallback) == (b, 2, False)


def test_anomaly_ties_prefer_fewer_fp_then_closer_to_default() -> None:
    d, o = t.AParams(*t.DEFAULT_A), t.AParams(0.99, 60, 0)
    assert t.select_anomaly([arow(o, 9, 1), arow(d, 9, 1)])[0].p == d
    assert t.select_anomaly([arow(d, 9, 2), arow(o, 9, 0)])[0].p == o


def test_anomaly_fallback_when_nothing_meets_the_budget() -> None:
    a, b = t.AParams(0.99, 30, 0), t.AParams(0.999, 120, 180)
    sel, feasible, fallback = t.select_anomaly([arow(a, 12, 9), arow(b, 3, 5)])
    assert (sel.p, feasible, fallback) == (b, 0, True)


def test_forecast_requires_no_false_forecast_then_lead_time() -> None:
    f1, f2, f3 = t.FParams(600, 0.9), t.FParams(900, 0.8), t.FParams(1200, 0.7)
    rows = [t.FRow(f1, 2, 2, 0, 300.0), t.FRow(f2, 2, 2, 0, 500.0), t.FRow(f3, 2, 2, 1, 900.0)]
    sel, feasible, fallback = t.select_forecast(rows)
    assert (sel.p, feasible, fallback) == (f2, 2, False)


def test_quiet_predicate_blocks_while_firing_and_after_resolution() -> None:
    others = [(T0, T0 + timedelta(seconds=100))]
    s = quiet_predicate(others, 120)
    assert not s(T0 - timedelta(seconds=1))
    assert s(T0 + timedelta(seconds=50))  # still firing
    assert s(T0 + timedelta(seconds=219))  # < 120 s after resolution
    assert not s(T0 + timedelta(seconds=220))
    assert not quiet_predicate(others, 0)(T0 + timedelta(seconds=50))
    assert quiet_predicate([(T0, None)], 60)(T0 + timedelta(hours=1))  # never resolved


def test_quiet_window_delays_but_does_not_drop_a_lasting_breach() -> None:
    pts = [(T0 + timedelta(seconds=15 * i), True) for i in range(40)]
    kw: dict[str, Any] = {
        "clear_for_seconds": 60, "max_gap": 40.0, "tolerance": 20.0,
        "rule_key": "ml_anomaly", "hostname": "web-01", "label": "", "metric": "ml.anomaly_score",
    }  # fmt: skip
    plain = stream_alerts(pts, for_seconds=60, **kw)
    quiet = stream_alerts(pts, for_seconds=60, suppress=quiet_predicate([(T0, T0)], 300), **kw)
    assert len(plain) == len(quiet) == 1
    assert quiet[0].started_at > plain[0].started_at


def test_config_validates_quantile_and_quiet() -> None:
    import pytest

    base = {"enabled": True, "message_uz": "x {server}"}
    assert (
        AnomalyConfig.model_validate({**base, "threshold_quantile": 0.99}).threshold_quantile
        == 0.99
    )
    with pytest.raises(ValueError):
        AnomalyConfig.model_validate({**base, "threshold_quantile": 0.9})
    with pytest.raises(ValueError):
        AnomalyConfig.model_validate(
            {**base, "threshold_quantile": 0.99, "threshold_override": 0.5}
        )


def test_subtract_intervals_cuts_a_build_window_out_of_training_data() -> None:
    from uuid import uuid4

    from app.analyzer.ml.train import CleanWindow, subtract_intervals

    w = CleanWindow(uuid4(), "soak", "k", T0, T0 + timedelta(hours=1))
    cut = [(T0 + timedelta(minutes=20), T0 + timedelta(minutes=30))]
    out = subtract_intervals([w], cut)
    assert [(x.lo, x.hi) for x in out] == [
        (T0, T0 + timedelta(minutes=20)),
        (T0 + timedelta(minutes=30), T0 + timedelta(hours=1)),
    ]
    # a piece shorter than MIN_WINDOW_SECONDS is dropped; a disjoint cut changes nothing
    near = [(T0 + timedelta(minutes=2), T0 + timedelta(minutes=30))]
    assert [(x.lo, x.hi) for x in subtract_intervals([w], near)] == [
        (T0 + timedelta(minutes=30), T0 + timedelta(hours=1))
    ]
    assert subtract_intervals([w], [(T0 + timedelta(hours=2), T0 + timedelta(hours=3))]) == [w]
