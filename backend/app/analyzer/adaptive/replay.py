"""Offline replay of recorded samples through the SAME decision code as the live analyzer.

``replay_series`` feeds one series through ``detectors.advance`` (the function the live runner
also calls) and keeps the alert open/close bookkeeping in memory instead of the alerts table.
No database writes, no clock: used by the Stage 8 parameter search (app.experiments.tuning).

Differences from the live path, by construction (documented in docs/adaptive.md):
  * an alert's start/resolve time is the timestamp of the sample that triggered it (live: the
    analyzer cycle time, up to analyzer_interval_seconds later);
  * server maintenance windows are not replayed (the testbed has none);
  * `_resolve_stale_alerts` (silent agent) is not replayed.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase

from app.analyzer.adaptive.config import AdaptiveConfig
from app.analyzer.adaptive.detectors import Act, DetectorConfig, SeriesState, advance, signature

Sample = tuple[datetime, float]
# {(hostname, metric, label): samples ascending by ts}
SeriesData = Mapping[tuple[str, str, str], Iterable[Sample]]


@dataclass(frozen=True)
class ReplayAlert:
    rule_key: str
    hostname: str
    label: str
    metric: str
    started_at: datetime
    resolved_at: datetime | None


def replay_series(
    det: DetectorConfig,
    hostname: str,
    label: str,
    samples: Iterable[Sample],
    *,
    max_gap: float,
    max_freeze: float,
    tolerance: float,
) -> list[ReplayAlert]:
    st = SeriesState(sig=signature(det))
    out: list[ReplayAlert] = []
    open_idx: int | None = None
    for ts, value in samples:
        _, act = advance(
            det, st, ts, value, alerting=open_idx is not None, maintenance=False,
            historic=False, max_gap=max_gap, max_freeze=max_freeze, tolerance=tolerance,
        )  # fmt: skip
        if act is Act.FIRE:
            out.append(ReplayAlert(det.key, hostname, label, det.metric, ts, None))
            open_idx = len(out) - 1
        elif act is Act.RESOLVE and open_idx is not None:
            a = out[open_idx]
            out[open_idx] = ReplayAlert(a.rule_key, a.hostname, a.label, a.metric, a.started_at, ts)
            open_idx = None
    return out


def replay_config(
    cfg: AdaptiveConfig, data: SeriesData, *, max_gap: float, tolerance: float
) -> list[ReplayAlert]:
    """All alerts the enabled detectors of `cfg` would raise on `data`, sorted by start time."""
    alerts: list[ReplayAlert] = []
    for det in cfg.enabled():
        for (hostname, metric, label), samples in data.items():
            if metric != det.metric or not fnmatchcase(label, det.label_glob):
                continue
            alerts += replay_series(
                det, hostname, label, samples, max_gap=max_gap,
                max_freeze=cfg.max_freeze_seconds, tolerance=tolerance,
            )  # fmt: skip
    return sorted(alerts, key=lambda a: (a.started_at, a.rule_key, a.hostname, a.label))
