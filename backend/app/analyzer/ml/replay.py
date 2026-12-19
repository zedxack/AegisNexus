"""Offline replay of recorded samples through the SAME evidence + decision code as the live
analyzer (ADR 0009 section 8). Streaming bookkeeping (RunTracker) instead of the alerts table;
a test proves it agrees with window.trailing_run, which the live path uses.

Differences from the live path, by construction (as for the Stage 8 replay):
  * an alert starts/resolves at the timestamp of the sample that triggered it (live: the analyzer
    cycle, up to analyzer_interval_seconds later);
  * maintenance windows and `_resolve_stale_*` are not replayed (the testbed has none).
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from fnmatch import fnmatchcase

from app.analyzer.adaptive.replay import ReplayAlert
from app.analyzer.adaptive.run import RunTracker
from app.analyzer.ml.config import AnomalyConfig, ForecastConfig, MlConfig
from app.analyzer.ml.detect import anomaly_scores
from app.analyzer.ml.features import build_frame
from app.analyzer.ml.forecast import forecast_series
from app.analyzer.ml.model import LoadedModel
from app.analyzer.ml.runner import ANOMALY_METRIC

Sample = tuple[datetime, float]
SeriesData = Mapping[tuple[str, str, str], Iterable[Sample]]  # {(host, metric, label): samples}
# non-ML alerts per host: (started_at, resolved_at or None = still firing)
OtherAlerts = Mapping[str, Sequence[tuple[datetime, datetime | None]]]


def quiet_predicate(
    others: Sequence[tuple[datetime, datetime | None]], quiet_seconds: int
) -> Callable[[datetime], bool]:
    """suppress(ts): a non-ML alert is firing at ts or was resolved < quiet_seconds before ts
    (the live analyzer's `_in_quiet_window`, evaluated on the recorded alerts)."""
    q = timedelta(seconds=quiet_seconds)

    def suppress(ts: datetime) -> bool:
        return quiet_seconds > 0 and any(a <= ts and (b is None or ts - b < q) for a, b in others)

    return suppress


def stream_alerts(
    evidence: Iterable[tuple[datetime, bool]],
    *,
    rule_key: str,
    hostname: str,
    label: str,
    metric: str,
    for_seconds: float,
    clear_for_seconds: float,
    max_gap: float,
    tolerance: float,
    suppress: Callable[[datetime], bool] | None = None,
) -> list[ReplayAlert]:
    """(ts, breaching) per evidence point -> alerts, with static-rule semantics. `suppress(ts)`
    blocks OPENING an alert (quiet window); a breach that outlasts it opens the alert later."""
    tr = RunTracker()
    out: list[ReplayAlert] = []
    open_idx: int | None = None
    for ts, breaching in evidence:
        tr.observe(ts, breaching, max_gap)
        if open_idx is None:
            if tr.fires(for_seconds, tolerance) and not (suppress and suppress(ts)):
                out.append(ReplayAlert(rule_key, hostname, label, metric, ts, None))
                open_idx = len(out) - 1
        elif tr.clears(clear_for_seconds, tolerance):
            a = out[open_idx]
            out[open_idx] = ReplayAlert(a.rule_key, a.hostname, a.label, a.metric, a.started_at, ts)
            open_idx = None
    return out


def replay_anomaly(
    cfg: AnomalyConfig, model: LoadedModel, data: SeriesData, *, max_gap: float, tolerance: float,
    others: OtherAlerts | None = None,
) -> list[ReplayAlert]:  # fmt: skip
    per_host: dict[str, dict[tuple[str, str], list[Sample]]] = defaultdict(dict)
    for (host, metric, label), samples in data.items():
        per_host[host][(metric, label)] = list(samples)
    out: list[ReplayAlert] = []
    for host, host_samples in sorted(per_host.items()):
        nm = model.nodes.get(host)
        frame = build_frame(host_samples)
        if nm is None or frame is None:
            continue
        thr = model.threshold(host, cfg.threshold_override, cfg.threshold_quantile)
        series, _ = anomaly_scores(frame, nm, cfg, max_gap, spec=model.manifest.feature_spec)
        out += stream_alerts(
            [(ts, s > thr) for ts, s in series], rule_key=cfg.key, hostname=host, label="",
            metric=ANOMALY_METRIC, for_seconds=cfg.for_seconds,
            clear_for_seconds=cfg.clear_for_seconds, max_gap=max_gap, tolerance=tolerance,
            suppress=quiet_predicate((others or {}).get(host, ()), cfg.quiet_after_seconds),
        )  # fmt: skip
    return out


def replay_forecast(
    cfg: ForecastConfig, data: SeriesData, *, max_gap: float, tolerance: float
) -> list[ReplayAlert]:
    out: list[ReplayAlert] = []
    for (host, metric, label), samples in sorted(data.items()):
        if metric != cfg.metric or not fnmatchcase(label, cfg.label_glob):
            continue
        pts = forecast_series(list(samples), cfg)
        out += stream_alerts(
            [(ts, eta <= cfg.horizon_seconds) for ts, eta, _ in pts], rule_key=cfg.key,
            hostname=host, label=label, metric=cfg.metric, for_seconds=cfg.for_seconds,
            clear_for_seconds=cfg.clear_for_seconds, max_gap=max_gap, tolerance=tolerance,
        )  # fmt: skip
    return out


def replay_ml(
    cfg: MlConfig, model: LoadedModel | None, data: SeriesData, *, max_gap: float, tolerance: float,
    others: OtherAlerts | None = None,
) -> list[ReplayAlert]:  # fmt: skip
    """All alerts the enabled ML detectors would raise on `data`, sorted by start time."""
    data = {k: list(v) for k, v in data.items()}
    out: list[ReplayAlert] = []
    if cfg.anomaly and cfg.anomaly.enabled and model is not None:
        out += replay_anomaly(
            cfg.anomaly, model, data, max_gap=max_gap, tolerance=tolerance, others=others
        )
    if cfg.forecast and cfg.forecast.enabled:
        out += replay_forecast(cfg.forecast, data, max_gap=max_gap, tolerance=tolerance)
    return sorted(out, key=lambda a: (a.started_at, a.rule_key, a.hostname, a.label))
