"""Pure decision functions shared by the live analyzer and the offline replay (ADR 0009).

Both turn raw samples into a time series of "evidence" (anomaly score / predicted time to full)
and then use the SAME sustained-breach logic as the static rules (window.trailing_run live,
its streaming twin adaptive.run.RunTracker in replay; a test proves they agree).
"""

from collections.abc import Sequence
from datetime import datetime

import numpy as np

from app.analyzer.ml.config import AnomalyConfig, ForecastConfig
from app.analyzer.ml.features import FEATURE_SPEC_VERSION, Frame, window_features
from app.analyzer.ml.forecast import NO_ETA, Trend, theil_sen
from app.analyzer.ml.model import NodeModel

Series = Sequence[tuple[datetime, float]]


def anomaly_scores(
    frame: Frame,
    nm: NodeModel,
    cfg: AnomalyConfig,
    max_gap: float,
    last: int | None = None,
    spec: str = FEATURE_SPEC_VERSION,
) -> tuple[list[tuple[datetime, float]], np.ndarray]:
    """(score series, feature matrix) for the windows ending at the last `last` rows (all rows
    when None). Windows that are too short / contain a hole are skipped (no evidence)."""
    n = len(frame)
    ends = range(n) if last is None else range(max(0, n - last), n)
    idx, x = window_features(frame, cfg.window_seconds, cfg.min_rows, max_gap, list(ends), spec)
    if not idx:
        return [], x
    scores = nm.score(x)
    return [(frame.ts[i], float(s)) for i, s in zip(idx, scores, strict=True)], x


def forecast_eta(trend: Trend | None, cfg: ForecastConfig) -> float:
    """Predicted seconds to cfg.limit_percent, or NO_ETA when the series does not qualify as a
    real, sustained rise (too few points, too slow, too low, or not monotonic enough)."""
    if trend is None or trend.n < cfg.min_points:
        return NO_ETA
    if (
        trend.slope_pph < cfg.min_slope_pph
        or trend.level < cfg.min_used_percent
        or trend.positive_fraction < cfg.min_positive_fraction
    ):
        return NO_ETA
    return trend.eta_seconds(cfg.limit_percent)


def forecast_series(
    series: Series, cfg: ForecastConfig, last: int | None = None
) -> list[tuple[datetime, float, Trend | None]]:
    """(ts, eta seconds or inf, trend) for the windows ending at the last `last` samples."""
    n = len(series)
    out: list[tuple[datetime, float, Trend | None]] = []
    lo = 0
    for e in range(0 if last is None else max(0, n - last), n):
        t_end = series[e][0].timestamp()
        while series[lo][0].timestamp() <= t_end - cfg.window_seconds:
            lo += 1
        trend = theil_sen(series[lo : e + 1])
        out.append((series[e][0], forecast_eta(trend, cfg), trend))
    return out
