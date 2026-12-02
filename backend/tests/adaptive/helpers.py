import random
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.analyzer.adaptive.config import (
    CusumDetector,
    EwmaDetector,
    FlappingDetector,
    Seasonality,
)
from app.analyzer.adaptive.detectors import SeriesState, Verdict, step

STEP = 15.0
GAP = 40.0
MAX_FREEZE = 3600.0
T0 = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)  # epoch-aligned to any period dividing 86400


def ewma_cfg(**kw: object) -> EwmaDetector:
    base: dict[str, object] = dict(
        key="t_ewma", kind="ewma", metric="cpu.percent", k=4.0, alpha=0.05, min_sigma=2.0,
        warmup_samples=50, for_seconds=60, clear_for_seconds=60,
        message_uz="{server} {label} {value} {baseline} {threshold} {for_seconds}",
    )  # fmt: skip
    return EwmaDetector.model_validate(base | kw)


def cusum_cfg(**kw: object) -> CusumDetector:
    base: dict[str, object] = dict(
        key="t_cusum", kind="cusum", metric="mem.percent", alpha_slow=0.002, allowance=0.5,
        h=12.0, min_sigma=1.0, warmup_samples=100, for_seconds=30, clear_for_seconds=60,
        message_uz="{value}",
    )  # fmt: skip
    return CusumDetector.model_validate(base | kw)


def flap_cfg(**kw: object) -> FlappingDetector:
    base: dict[str, object] = dict(
        key="t_flap", kind="flapping", metric="service.up", window_seconds=300,
        min_transitions=4, clear_for_seconds=60, message_uz="{value}",
    )  # fmt: skip
    return FlappingDetector.model_validate(base | kw)


def seasonality(**kw: object) -> Seasonality:
    base: dict[str, object] = dict(
        period_seconds=600, buckets=4, min_bucket_samples=3, alpha_bucket=0.3
    )
    return Seasonality.model_validate(base | kw)


def noise(seed: int, n: int, sd: float) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(0.0, sd) for _ in range(n)]


def feed(
    cfg: EwmaDetector | CusumDetector | FlappingDetector,
    st: SeriesState,
    values: Iterable[float],
    start: datetime = T0,
    *,
    alert_firing: bool = False,
    max_freeze: float = MAX_FREEZE,
) -> list[Verdict]:
    """Feed values at 15 s spacing starting at `start` (continuing after st.last_ts if set)."""
    if st.last_ts is not None and start <= st.last_ts:
        start = st.last_ts + timedelta(seconds=STEP)
    out: list[Verdict] = []
    for i, v in enumerate(values):
        verdict = step(
            cfg, st, start + timedelta(seconds=STEP * i), v, alert_firing=alert_firing,
            max_gap=GAP, max_freeze=max_freeze,
        )  # fmt: skip
        assert verdict is not None
        out.append(verdict)
    return out
