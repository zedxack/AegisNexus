"""Feature pipeline + Theil-Sen forecast (pure functions)."""

import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from app.analyzer.ml.config import ForecastConfig, load_config
from app.analyzer.ml.features import FEATURE_NAMES, SIGNALS, build_frame, window_features
from app.analyzer.ml.forecast import NO_ETA, forecast_eta, forecast_series, theil_sen

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def samples(n: int, step: float = 15, skip: set[int] = frozenset()):  # type: ignore[no-untyped-def]
    ts = [T0 + timedelta(seconds=step * i) for i in range(n) if i not in skip]
    out = {}
    for metric, _ in SIGNALS:
        out[(metric, "")] = [(t, 10.0 + i) for i, t in enumerate(ts)]
    return out, ts


def test_frame_sums_nics_and_log_transforms_throughput() -> None:
    s, ts = samples(4)
    s[("net.rx_bps", "eth0")] = [(t, 100.0) for t in ts]
    s[("net.rx_bps", "eth1")] = [(t, 200.0) for t in ts]
    del s[("net.rx_bps", "")]
    f = build_frame(s)
    assert f is not None and len(f) == 4
    col = [m for m, _ in SIGNALS].index("net.rx_bps")
    assert np.allclose(f.x[:, col], np.log1p(300.0))
    assert f.x[0, 0] == 10.0  # cpu: identity


def test_frame_drops_rows_with_a_missing_signal_and_needs_all_signals() -> None:
    s, _ = samples(5)
    s[("cpu.percent", "")] = s[("cpu.percent", "")][:3]
    f = build_frame(s)
    assert f is not None and len(f) == 3
    del s[("mem.percent", "")]
    assert build_frame(s) is None


def test_window_features_values_on_a_linear_ramp() -> None:
    s, _ = samples(12)
    f = build_frame(s)
    assert f is not None
    idx, x = window_features(f, window_seconds=120, min_rows=6, max_gap=40)
    assert idx[0] >= 5 and x.shape[1] == len(FEATURE_NAMES) == 18
    last = x[-1]
    # cpu = 10 + i, 15 s steps => slope 4 units/min, window of 8 rows => std of 8 consecutive ints
    assert np.isclose(last[2], 4.0)
    assert np.isclose(last[1], np.std(np.arange(8)))
    assert np.isclose(last[0], 10 + 11 - 3.5)


def test_window_with_a_hole_or_too_few_rows_is_skipped() -> None:
    s, _ = samples(14, skip={7, 8, 9})  # 60 s hole
    f = build_frame(s)
    assert f is not None
    idx, _ = window_features(f, 120, 6, 40)
    ends = [f.ts[i] for i in idx]
    # windows ending within 120 s after the hole contain it => none of them is valid
    hole_end = T0 + timedelta(seconds=10 * 15)
    assert not any(hole_end <= e < hole_end + timedelta(seconds=105) for e in ends)
    assert window_features(f, 120, 6, 40, ends=[0, 1])[0] == []  # too short


def test_serving_equals_training_features() -> None:
    s, _ = samples(30)
    f = build_frame(s)
    assert f is not None
    idx, x = window_features(f, 120, 6, 40)
    idx2, x2 = window_features(f, 120, 6, 40, ends=idx[-3:])
    assert idx2 == idx[-3:] and np.array_equal(x[-3:], x2)


def line(n: int, slope_pps: float, y0: float = 30.0, noise: float = 0.0, seed: int = 1):  # type: ignore[no-untyped-def]
    rng = random.Random(seed)
    return [
        (T0 + timedelta(seconds=15 * i), y0 + slope_pps * 15 * i + rng.gauss(0, noise))
        for i in range(n)
    ]


def test_theil_sen_recovers_a_line_and_its_eta() -> None:
    tr = theil_sen(line(40, 0.05))
    assert tr is not None
    assert np.isclose(tr.slope_pps, 0.05) and np.isclose(tr.level, 30 + 0.05 * 15 * 39)
    assert tr.positive_fraction == 1.0
    assert np.isclose(tr.eta_seconds(100), (100 - tr.level) / 0.05)
    assert tr.slope_pph == tr.slope_pps * 3600


def test_theil_sen_is_robust_to_outliers_where_least_squares_is_not() -> None:
    pts = line(40, 0.05)
    pts[10] = (pts[10][0], 95.0)
    pts[30] = (pts[30][0], -20.0)
    tr = theil_sen(pts)
    t = np.array([p[0].timestamp() for p in pts])
    ols = np.polyfit(t - t[0], [p[1] for p in pts], 1)[0]
    assert tr is not None and abs(tr.slope_pps - 0.05) < 0.002
    assert abs(ols - 0.05) > abs(tr.slope_pps - 0.05)


def test_flat_and_falling_series_have_no_eta_and_too_short_is_none() -> None:
    flat = theil_sen(line(40, 0.0))
    assert flat is not None and flat.eta_seconds(100) == NO_ETA
    assert theil_sen(line(2, 0.1)) is None
    fall = theil_sen(line(40, -0.01))
    assert fall is not None and fall.eta_seconds(100) == NO_ETA


def cfg(**kw: object) -> ForecastConfig:
    base = dict(window_seconds=600, min_points=20, limit_percent=95, horizon_seconds=3600,
                min_slope_pph=1.0, min_used_percent=20, for_seconds=60, clear_for_seconds=60,
                message_uz="{server} {eta_min:.0f}")  # fmt: skip
    return ForecastConfig.model_validate(base | kw)


def test_forecast_eta_gates() -> None:
    c = cfg()
    ramp = theil_sen(line(40, 0.05, y0=30))
    assert ramp is not None and 0 < forecast_eta(ramp, c) < 3600
    assert forecast_eta(theil_sen(line(40, 0.0, y0=50, noise=0.2)), c) == NO_ETA  # flat+noise
    assert forecast_eta(theil_sen(line(40, 0.05, y0=-30)), c) == NO_ETA  # below min_used
    assert forecast_eta(theil_sen(line(10, 0.05)), c) == NO_ETA  # too few points
    assert forecast_eta(theil_sen(line(40, 0.0002, y0=40)), c) == NO_ETA  # < 1 %/h
    step = [(T0 + timedelta(seconds=15 * i), 40.0 if i < 20 else 60.0) for i in range(40)]
    assert forecast_eta(theil_sen(step), c) == NO_ETA  # a one-off stair is not a trend


def test_forecast_series_eta_shrinks_and_error_is_small_on_a_clean_ramp() -> None:
    c = cfg()
    pts = line(80, 0.05, y0=20)
    truth = pts[0][0] + timedelta(seconds=(95 - 20) / 0.05)
    ev = [(t, eta) for t, eta, _ in forecast_series(pts, c) if eta != NO_ETA]
    assert ev and all(
        abs((t + timedelta(seconds=eta) - truth).total_seconds()) < 1 for t, eta in ev
    )


def test_standalone_forecast_matches_pre_split_exactly() -> None:
    path = Path(__file__).resolve().parents[3] / "deploy/rules/ml.yml"
    cfg = load_config(path, anomaly=False).forecast
    assert cfg is not None
    start = datetime(2026, 1, 1, tzinfo=UTC)
    series = [
        (start + timedelta(seconds=15 * i), 30.0 + i / 2 + (5.0 if i % 13 == 0 else 0.0))
        for i in range(90)
    ]
    values = forecast_series(series, cfg)
    assert len(values) == 90
    assert sum(eta != NO_ETA for _, eta, _ in values) == 71
    # Captured before the split from 510c9bb with the same synthetic input and checked-in
    # rule config. Hex floats compare every ETA and fitted trend without rounding.
    payload = [
        (
            ts.isoformat(),
            eta.hex(),
            (trend.slope_pps.hex(), trend.level.hex(), trend.positive_fraction.hex(), trend.n)
            if trend
            else None,
        )
        for ts, eta, trend in values
    ]
    digest = hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
    assert digest == "8855716bec9495840982b6ba42982da60db087361c79cafac79da94347223270"
