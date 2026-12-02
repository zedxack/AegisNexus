"""The three detectors as pure state-transition functions (no I/O, no clock).

``step(cfg, state, ts, value, alert_firing, ...)`` consumes ONE sample (ascending ts) and returns
a Verdict; the caller turns verdicts into alerts via ``state.run`` (sustained-window logic).

Anti-poisoning: a baseline is NOT updated by a sample that is anomalous or while the series has a
firing alert (otherwise the fault would teach the detector that the fault is normal). The freeze
is bounded by ``max_freeze_seconds`` so a permanent level change is eventually accepted.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from app.analyzer.adaptive.config import CusumDetector, EwmaDetector, FlappingDetector
from app.analyzer.adaptive.ewma import Ewma
from app.analyzer.adaptive.run import RunTracker

MAIN_BUCKET = -1  # detector_state.bucket of the series' main row
RESID_MIN_N = 30  # residual samples needed before the residual sigma replaces the global one

DetectorConfig = EwmaDetector | CusumDetector | FlappingDetector


@dataclass(slots=True)
class Verdict:
    breaching: bool
    value: float  # observed value (flapping: transitions in the window)
    baseline: float  # expected value (cusum: slow mean; flapping: 0)
    threshold: float  # ewma: baseline + k*sigma; cusum: h; flapping: min_transitions
    ready: bool  # warm-up finished: a detector may fire


@dataclass(slots=True)
class SeriesState:
    main: Ewma = field(default_factory=Ewma)  # ewma: global baseline; cusum: slow baseline
    resid: Ewma = field(default_factory=Ewma)  # ewma+seasonality: residual vs bucket mean
    buckets: dict[int, Ewma] = field(default_factory=dict)
    dirty_buckets: set[int] = field(default_factory=set)
    score: float = 0.0  # cusum
    transitions: list[datetime] = field(default_factory=list)  # flapping
    prev_up: bool | None = None
    run: RunTracker = field(default_factory=RunTracker)
    last_ts: datetime | None = None
    frozen_since: datetime | None = None
    sig: str = ""  # detector signature (kind + seasonality) the stored buckets belong to

    def main_json(self) -> dict[str, Any]:
        return {
            "main": self.main.to_json(),
            "resid": self.resid.to_json(),
            "score": self.score,
            "transitions": [t.isoformat() for t in self.transitions],
            "prev_up": self.prev_up,
            "run": self.run.to_json(),
            "last_ts": self.last_ts.isoformat() if self.last_ts else None,
            "frozen_since": self.frozen_since.isoformat() if self.frozen_since else None,
            "sig": self.sig,
        }

    @classmethod
    def from_rows(
        cls, main: dict[str, Any] | None, buckets: dict[int, dict[str, Any]]
    ) -> "SeriesState":
        st = cls()
        if main is not None:
            st.main = Ewma.from_json(main["main"])
            st.resid = Ewma.from_json(main["resid"])
            st.score = float(main["score"])
            st.transitions = [datetime.fromisoformat(t) for t in main["transitions"]]
            st.prev_up = main["prev_up"]
            st.run = RunTracker.from_json(main["run"])
            st.last_ts = datetime.fromisoformat(main["last_ts"]) if main["last_ts"] else None
            st.frozen_since = (
                datetime.fromisoformat(main["frozen_since"]) if main["frozen_since"] else None
            )
        st.buckets = {b: Ewma.from_json(j) for b, j in buckets.items()}
        return st


def signature(cfg: DetectorConfig) -> str:
    if isinstance(cfg, EwmaDetector) and cfg.seasonality is not None:
        s = cfg.seasonality
        return f"ewma:{s.period_seconds:g}:{s.buckets}"
    return cfg.kind


def bucket_of(ts: datetime, period_seconds: float, buckets: int) -> int:
    """Phase bucket of ts in the cycle (epoch-aligned: bucket 0 starts where epoch % period = 0)."""
    phase = (ts.timestamp() % period_seconds) / period_seconds
    return min(int(phase * buckets), buckets - 1)


def _frozen(st: SeriesState, ts: datetime, want_freeze: bool, max_freeze: float) -> bool:
    """Freeze decision with the time cap."""
    if not want_freeze:
        st.frozen_since = None
        return False
    if st.frozen_since is None:
        st.frozen_since = ts
    return (ts - st.frozen_since).total_seconds() <= max_freeze


def step_ewma(
    cfg: EwmaDetector, st: SeriesState, ts: datetime, x: float, alert_firing: bool,
    max_freeze: float,
) -> Verdict:  # fmt: skip
    seas = cfg.seasonality
    b = bucket_of(ts, seas.period_seconds, seas.buckets) if seas else None
    bk = st.buckets.get(b) if b is not None else None
    use_bucket = seas is not None and bk is not None and bk.n >= seas.min_bucket_samples
    expected = bk.mean if use_bucket and bk is not None else st.main.mean
    src = st.resid if use_bucket and st.resid.n >= RESID_MIN_N else st.main
    sigma = max(src.std, cfg.min_sigma)
    threshold = expected + cfg.k * sigma
    ready = st.main.n >= cfg.warmup_samples
    breaching = ready and x > threshold and x >= cfg.min_value and (x - expected) >= cfg.min_delta
    if not _frozen(st, ts, ready and (breaching or alert_firing), max_freeze):
        st.main.update(x, cfg.alpha)
        if seas is not None and b is not None:
            st.buckets.setdefault(b, Ewma()).update(x, seas.alpha_bucket)
            st.dirty_buckets.add(b)
            if use_bucket:
                st.resid.update(x - expected, cfg.alpha)
    return Verdict(breaching, x, expected, threshold, ready)


def step_cusum(
    cfg: CusumDetector, st: SeriesState, ts: datetime, x: float, alert_firing: bool,
    max_freeze: float,
) -> Verdict:  # fmt: skip
    slow = st.main
    ready = slow.n >= cfg.warmup_samples
    baseline = slow.mean
    if ready:
        z = (x - slow.mean) / max(slow.std, cfg.min_sigma)
        st.score = min(max(0.0, st.score + z - cfg.allowance), cfg.cap_multiple * cfg.h)
    breaching = ready and st.score > cfg.h and x >= cfg.min_value
    want = ready and (st.score >= cfg.freeze_fraction * cfg.h or alert_firing)
    if not _frozen(st, ts, want, max_freeze):
        slow.update(x, cfg.alpha_slow)
    return Verdict(breaching, x, baseline, cfg.h, ready)


def step_flapping(
    cfg: FlappingDetector, st: SeriesState, ts: datetime, x: float, max_gap: float
) -> Verdict:
    up = x > 0.5
    if st.last_ts is not None and (ts - st.last_ts).total_seconds() > max_gap:
        st.prev_up = None  # a flip across a hole in the data is unobservable
    if st.prev_up is not None and up != st.prev_up:
        st.transitions.append(ts)
    st.prev_up = up
    horizon = ts.timestamp() - cfg.window_seconds
    st.transitions = [t for t in st.transitions if t.timestamp() >= horizon]
    n = len(st.transitions)
    return Verdict(n >= cfg.min_transitions, float(n), 0.0, float(cfg.min_transitions), True)


def step(
    cfg: DetectorConfig, st: SeriesState, ts: datetime, x: float, *, alert_firing: bool,
    max_gap: float, max_freeze: float,
) -> Verdict | None:  # fmt: skip
    """Feed one sample. Returns None for a duplicate / out-of-order sample (ignored)."""
    if st.last_ts is not None and ts <= st.last_ts:
        return None
    if not math.isfinite(x):
        return None  # NaN/inf would poison the baseline (and cannot be stored as jsonb)
    if isinstance(cfg, EwmaDetector):
        v = step_ewma(cfg, st, ts, x, alert_firing, max_freeze)
    elif isinstance(cfg, CusumDetector):
        v = step_cusum(cfg, st, ts, x, alert_firing, max_freeze)
    else:
        v = step_flapping(cfg, st, ts, x, max_gap)
    st.run.observe(ts, v.breaching, max_gap)
    st.last_ts = ts
    return v


class Act(Enum):
    NONE = "none"
    FIRE = "fire"
    RESOLVE = "resolve"


def advance(
    cfg: DetectorConfig, st: SeriesState, ts: datetime, x: float, *, alerting: bool,
    maintenance: bool, historic: bool, max_gap: float, max_freeze: float, tolerance: float,
) -> tuple[Verdict | None, Act]:  # fmt: skip
    """One sample through the detector AND the alert decision (fire / resolve). The ONLY place
    where the live analyzer (runner.py) and the offline replay (replay.py) decide, so they cannot
    drift apart. `alerting` = this series has a firing alert; `historic` = the sample is a
    back-fill (trains the baseline, never acts)."""
    # A maintenance window is expected to misbehave: never learn from it.
    verdict = step(
        cfg, st, ts, x, alert_firing=alerting or maintenance, max_gap=max_gap,
        max_freeze=max_freeze,
    )  # fmt: skip
    if verdict is None or historic:
        return verdict, Act.NONE
    if not alerting:
        if not maintenance and st.run.fires(cfg.for_seconds, tolerance):
            return verdict, Act.FIRE
    elif st.run.clears(cfg.clear_for_seconds, tolerance):
        return verdict, Act.RESOLVE
    return verdict, Act.NONE
