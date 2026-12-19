"""Read-only view of the adaptive baseline + disk forecast for the dashboard (ADR 0010 s.6).

Re-uses the analyzer's own types (SeriesState, bucket_of, theil_sen, forecast_eta) so the band the
dashboard draws is exactly what the detector uses; nothing is written.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.adaptive.config import AdaptiveConfigError, EwmaDetector, load_config
from app.analyzer.adaptive.detectors import RESID_MIN_N, SeriesState, bucket_of, signature
from app.analyzer.ml.config import ForecastConfig, MlConfigError
from app.analyzer.ml.config import load_config as load_ml_config
from app.core.config import Settings


@lru_cache(maxsize=4)
def _adaptive(path: Path, mtime: float) -> list[EwmaDetector]:
    try:
        return [d for d in load_config(path).enabled() if isinstance(d, EwmaDetector)]
    except AdaptiveConfigError:
        return []


def ewma_detector_for(settings: Settings, metric: str) -> EwmaDetector | None:
    path = settings.adaptive_file
    if not path.exists():
        return None
    for d in _adaptive(path, path.stat().st_mtime):
        if d.metric == metric:
            return d
    return None


@lru_cache(maxsize=4)
def _forecast_cfg(path: Path, mtime: float) -> ForecastConfig | None:
    try:
        return load_ml_config(path, anomaly=False).forecast
    except MlConfigError:
        return None


def forecast_config(settings: Settings) -> ForecastConfig | None:
    if not settings.forecast_enabled:
        return None
    path = settings.ml_file
    if not path.exists():
        return None
    cfg = _forecast_cfg(path, path.stat().st_mtime)
    return cfg if cfg is not None and cfg.enabled else None


@dataclass
class Baseline:
    """The detector's current idea of "normal" for one series."""

    detector: str
    cfg: EwmaDetector
    state: SeriesState

    @property
    def ready(self) -> bool:
        return self.state.main.n >= self.cfg.warmup_samples

    def expected_at(self, ts: datetime) -> tuple[float, float]:
        """(expected value, sigma) at `ts`, as step_ewma computes them."""
        seas = self.cfg.seasonality
        st = self.state
        bk = None
        if seas is not None:
            bk = st.buckets.get(bucket_of(ts, seas.period_seconds, seas.buckets))
        use_bucket = seas is not None and bk is not None and bk.n >= seas.min_bucket_samples
        expected = bk.mean if use_bucket and bk is not None else st.main.mean
        src = st.resid if use_bucket and st.resid.n >= RESID_MIN_N else st.main
        return expected, max(src.std, self.cfg.min_sigma)


async def load_baseline(
    conn: AsyncConnection, settings: Settings, server_id: UUID, metric: str, label: str
) -> Baseline | None:
    cfg = ewma_detector_for(settings, metric)
    if cfg is None:
        return None
    rows = (
        await conn.execute(
            text(
                "SELECT bucket, state FROM detector_state WHERE server_id = :s AND metric = :m "
                "AND label = :l AND detector = :d"
            ),
            {"s": server_id, "m": metric, "l": label, "d": cfg.key},
        )
    ).all()
    main = next((r.state for r in rows if r.bucket == -1), None)
    if main is None or main.get("sig") != signature(cfg):
        return None  # no state yet, or stored for another seasonality: not meaningful
    buckets = {r.bucket: r.state for r in rows if r.bucket >= 0}
    state = SeriesState.from_rows(main, buckets)
    return Baseline(cfg.key, cfg, state)


def band_json(base: Baseline | None, ts: datetime) -> dict[str, float] | None:
    if base is None or not base.ready:
        return None
    expected, sigma = base.expected_at(ts)
    k = base.cfg.k
    return {"expected": expected, "sigma": sigma, "lo": expected - k * sigma,
            "hi": expected + k * sigma}  # fmt: skip


def forecast_json(
    samples: list[tuple[datetime, float]], cfg: ForecastConfig
) -> dict[str, Any] | None:
    """Theil-Sen trend over the trailing `window_seconds` of `samples` (ascending)."""
    if not samples:
        return None
    from app.analyzer.ml.forecast import NO_ETA, forecast_eta, theil_sen

    t_end = samples[-1][0].timestamp()
    window = [(t, v) for t, v in samples if t.timestamp() > t_end - cfg.window_seconds]
    trend = theil_sen(window)
    if trend is None:
        return None
    eta = forecast_eta(trend, cfg)
    qualifies = eta != NO_ETA
    return {
        "qualifies": qualifies,  # false: flat / too slow / too low / not monotonic enough
        "eta_seconds": eta if qualifies else None,
        "eta_at": samples[-1][0] + timedelta(seconds=eta) if qualifies else None,
        "limit_percent": cfg.limit_percent,
        "level": trend.level,
        "slope_pph": trend.slope_pph,
        "positive_fraction": trend.positive_fraction,
        "n": trend.n,
        "window_seconds": cfg.window_seconds,
        "method": "theil_sen",
    }
