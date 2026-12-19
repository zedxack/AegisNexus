"""Disk-full forecast: Theil-Sen trend (pure; numpy only). ADR 0009 section 7.

Theil-Sen = the median of all pairwise slopes: unlike least squares one outlier or one stair-step
(a big file written once) does not tilt it; breakdown point ~29 %. The fitted line passes through
the median of the intercepts, so the "current level" is robust too.

Decision support, not a model: `positive_fraction` (share of pairs that rise) rejects a series that
is flat/noisy/stair-stepped even when its median slope happens to be positive.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from app.analyzer.ml.config import ForecastConfig

Series = Sequence[tuple[datetime, float]]

MAX_POINTS = 120  # the pairwise step is O(n^2): longer windows are thinned evenly
NO_ETA = float("inf")


@dataclass(frozen=True)
class Trend:
    slope_pps: float  # percentage points per second (Theil-Sen)
    level: float  # fitted value at the last sample time
    positive_fraction: float
    n: int

    @property
    def slope_pph(self) -> float:
        return self.slope_pps * 3600

    def eta_seconds(self, limit: float) -> float:
        """Seconds until the fitted line reaches `limit` (inf: not rising; 0: already there)."""
        if self.slope_pps <= 0:
            return NO_ETA
        return max(0.0, (limit - self.level) / self.slope_pps)


def theil_sen(series: Sequence[tuple[datetime, float]]) -> Trend | None:
    n0 = len(series)
    if n0 < 3:
        return None
    if n0 > MAX_POINTS:
        pick = np.linspace(0, n0 - 1, MAX_POINTS).round().astype(int)
        series = [series[i] for i in pick]
    t = np.array([ts.timestamp() for ts, _ in series])
    y = np.array([v for _, v in series])
    t -= t[-1]
    dt = t[None, :] - t[:, None]
    dy = y[None, :] - y[:, None]
    iu = np.triu_indices(len(t), k=1)
    dt, dy = dt[iu], dy[iu]
    ok = dt > 0
    if not ok.any():
        return None
    slopes = dy[ok] / dt[ok]
    slope = float(np.median(slopes))
    level = float(np.median(y - slope * t))  # fitted value at t = 0, i.e. the last sample time
    return Trend(slope, level, float((slopes > 0).mean()), n0)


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
