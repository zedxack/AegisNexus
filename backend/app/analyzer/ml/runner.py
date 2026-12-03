"""One ML evaluation pass inside the analyzer's cycle transaction (ADR 0009 section 6).

Stateless like the static rules: every cycle re-derives the evidence for the last few windows from
metric_samples and applies window.trailing_run, so there is no ML state to persist or corrupt.
Alerts get detector='ml' / 'forecast' (responder: diagnostics-only playbooks, see
responder.playbooks.STATISTICAL_DETECTORS) and share dedup/incident logic with static rules.
"""

import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from functools import partial
from uuid import UUID

import numpy as np
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer import engine as core
from app.analyzer.ml.config import AnomalyConfig, ForecastConfig, MlConfig
from app.analyzer.ml.detect import anomaly_scores, forecast_series
from app.analyzer.ml.features import (
    BASELINE_HISTORY_SECONDS,
    SIGNAL_METRICS,
    SPEC_V2,
    build_frame,
    feature_names,
)
from app.analyzer.ml.model import LoadedModel, describe, explain
from app.analyzer.window import should_fire, should_resolve, trailing_run
from app.core.config import Settings

log = logging.getLogger("aegisnexus.analyzer.ml")

ANOMALY_METRIC = "ml.anomaly_score"  # pseudo-metric of ml_anomaly alerts (a node-level signal)
SAMPLE_INTERVAL = 15.0  # agent report interval; only used to size the look-back


@dataclass
class MlRuntime:
    cfg: MlConfig
    model: LoadedModel | None  # None: ml_anomaly is OFF (no/invalid model); the forecast still runs


async def run_ml(
    conn: AsyncConnection,
    rt: MlRuntime,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    # Savepoints + catch: an ML bug must never roll back the cycle and silence the static rules.
    if rt.cfg.anomaly and (not rt.cfg.anomaly.enabled or rt.model is None):
        # detector off / no usable model: nothing may stay firing forever (reviewer finding)
        try:
            async with conn.begin_nested():
                await _resolve_orphans(conn, rt.cfg.anomaly.key, set(), now, result)
        except Exception:
            log.exception("resolving orphaned ml_anomaly alerts failed")
    if rt.cfg.anomaly and rt.cfg.anomaly.enabled and rt.model is not None:
        try:
            async with conn.begin_nested():
                await _run_anomaly(
                    conn, rt.cfg.anomaly, rt.model, settings, now, new_alerts, result
                )
        except Exception:
            log.exception("ml_anomaly failed this cycle; static rules unaffected")
    if rt.cfg.forecast and rt.cfg.forecast.enabled:
        try:
            async with conn.begin_nested():
                await _run_forecast(conn, rt.cfg.forecast, settings, now, new_alerts, result)
        except Exception:
            log.exception("disk_forecast failed this cycle; static rules unaffected")


async def _fetch(
    conn: AsyncConnection, metrics: set[str] | frozenset[str], since: datetime
) -> tuple[
    dict[UUID, tuple[str, str]], dict[UUID, dict[tuple[str, str], list[tuple[datetime, float]]]]
]:
    """({server_id: (hostname, status)}, {server_id: {(metric, label): [(ts, value)]}})."""
    rows = await conn.execute(
        text(
            "SELECT m.server_id, s.hostname, s.status, m.metric, m.label, m.ts, m.value "
            "FROM metric_samples m JOIN servers s ON s.id = m.server_id "
            "WHERE s.is_active AND m.metric = ANY(:metrics) AND m.ts >= :since "
            "ORDER BY m.server_id, m.metric, m.label, m.ts"
        ),
        {"metrics": sorted(metrics), "since": since},
    )
    meta: dict[UUID, tuple[str, str]] = {}
    data: dict[UUID, dict[tuple[str, str], list[tuple[datetime, float]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for r in rows:
        meta[r.server_id] = (r.hostname, r.status)
        data[r.server_id][(r.metric, r.label)].append((r.ts, r.value))
    return meta, data


def _above(threshold: float, value: float) -> bool:
    return value > threshold


def _tail(cfg_for: int, cfg_clear: int, gap: float) -> int:
    """How many trailing evidence points a decision may need."""
    return math.ceil((max(cfg_for, cfg_clear) + 2 * gap) / SAMPLE_INTERVAL) + 2


async def _run_anomaly(
    conn: AsyncConnection,
    cfg: AnomalyConfig,
    model: LoadedModel,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    gap = settings.sample_gap_seconds
    tail = _tail(cfg.for_seconds, cfg.clear_for_seconds, gap)
    spec = model.manifest.feature_spec
    lookback = cfg.window_seconds + tail * SAMPLE_INTERVAL + gap
    if spec == SPEC_V2:  # baseline-relative features need the history the baseline is built from
        lookback += BASELINE_HISTORY_SECONDS
    meta, data = await _fetch(conn, SIGNAL_METRICS, now - timedelta(seconds=lookback))
    firing = await core._firing_by_fingerprint(conn, cfg.key)
    kept: set[UUID] = set()
    for server_id, samples in data.items():
        hostname, status = meta[server_id]
        nm = model.nodes.get(hostname)
        frame = build_frame(samples)
        if nm is None or frame is None:
            continue  # unknown node (no model trained for it) or no complete rows: say nothing
        thr = model.threshold(hostname, cfg.threshold_override, cfg.threshold_quantile)
        if (existing := firing.get(core.fingerprint(server_id, cfg.key, ""))) is not None:
            kept.add(existing)
        series, x = anomaly_scores(frame, nm, cfg, gap, last=tail, spec=spec)
        run = trailing_run(series, partial(_above, thr), now, gap)
        alert_id = firing.get(core.fingerprint(server_id, cfg.key, ""))
        if alert_id is None:
            if (
                status != "maintenance"
                and should_fire(run, cfg.for_seconds, settings.window_tolerance_seconds)
                and not await _in_quiet_window(conn, server_id, cfg.quiet_after_seconds, now)
            ):
                assert run is not None
                top = describe(explain(nm, x[-1], cfg.explain_top, feature_names(spec)))
                alert = await core._fire_alert(
                    conn, now, server_id=server_id, hostname=hostname, rule_key=cfg.key,
                    metric=ANOMALY_METRIC, label="", severity=cfg.severity,
                    message=cfg.message_uz.format(
                        server=hostname, label="", value=run.last_value, threshold=thr,
                        baseline=0.0, slope=0.0, eta_min=0.0, top=top, for_seconds=cfg.for_seconds,
                    ),
                    observed=run.last_value, threshold=thr, first_breach_at=run.start,
                    detector="ml",
                )  # fmt: skip
                if alert:
                    new_alerts.append(alert)
                    result.fired += 1
                    kept.add(alert.id)
        elif should_resolve(run, cfg.clear_for_seconds, settings.window_tolerance_seconds):
            await core._resolve_alert(conn, now, alert_id, hostname, cfg.key, "")
            result.resolved += 1
    await _resolve_orphans(conn, cfg.key, kept, now, result)
    await _resolve_stale_node_alerts(conn, cfg.key, settings, now, result)


async def _in_quiet_window(
    conn: AsyncConnection, server_id: UUID, quiet_seconds: int, now: datetime
) -> bool:
    """True while a non-ML alert on this node is firing or resolved < quiet_seconds ago."""
    if quiet_seconds <= 0:
        return False
    return bool(
        await conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM alerts WHERE server_id = :s AND detector <> 'ml' "
                "AND (state = 'firing' OR resolved_at >= :cut))"
            ),
            {"s": server_id, "cut": now - timedelta(seconds=quiet_seconds)},
        )
    )


async def _resolve_orphans(
    conn: AsyncConnection, rule_key: str, keep: set[UUID], now: datetime, result: core.CycleResult
) -> None:
    """Resolve firing `rule_key` alerts that this cycle could not evaluate any more (node dropped
    from the model, detector or model switched off, signal missing): reason `no_model`."""
    rows = await conn.execute(
        text(
            "SELECT a.id, s.hostname FROM alerts a JOIN servers s ON s.id = a.server_id "
            "WHERE a.rule_key = :rk AND a.state = 'firing' AND a.id <> ALL(:keep)"
        ),
        {"rk": rule_key, "keep": list(keep)},
    )
    for r in rows.all():
        await core._resolve_alert(conn, now, r.id, r.hostname, rule_key, "", reason="no_model")
        result.resolved += 1


async def _resolve_stale_node_alerts(
    conn: AsyncConnection,
    rule_key: str,
    settings: Settings,
    now: datetime,
    result: core.CycleResult,
) -> None:
    """ml_anomaly belongs to a whole node, not to one metric series: resolve it (reason no_data)
    when the node has delivered no sample at all for stale_alert_seconds although it is online."""
    cutoff = now - timedelta(seconds=settings.stale_alert_seconds)
    rows = await conn.execute(
        text(
            "SELECT a.id, s.hostname FROM alerts a JOIN servers s ON s.id = a.server_id "
            "WHERE a.rule_key = :rk AND a.state = 'firing' AND s.is_active "
            "AND s.status = 'online' AND a.started_at < :cutoff AND NOT EXISTS ("
            "  SELECT 1 FROM metric_samples m WHERE m.server_id = a.server_id AND m.ts >= :cutoff)"
        ),
        {"rk": rule_key, "cutoff": cutoff},
    )
    for r in rows.all():
        await core._resolve_alert(conn, now, r.id, r.hostname, rule_key, "", reason="no_data")
        result.resolved += 1


async def _run_forecast(
    conn: AsyncConnection,
    cfg: ForecastConfig,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    gap = settings.sample_gap_seconds
    tail = _tail(cfg.for_seconds, cfg.clear_for_seconds, gap)
    lookback = cfg.window_seconds + tail * SAMPLE_INTERVAL + gap
    meta, data = await _fetch(conn, {cfg.metric}, now - timedelta(seconds=lookback))
    firing = await core._firing_by_fingerprint(conn, cfg.key)
    for server_id, series_by_key in data.items():
        hostname, status = meta[server_id]
        for (_metric, label), samples in series_by_key.items():
            if not fnmatchcase(label, cfg.label_glob):
                continue
            pts = [(ts, eta, tr) for ts, eta, tr in forecast_series(samples, cfg, last=tail)]
            run = trailing_run(
                [(ts, eta) for ts, eta, _ in pts], lambda v: v <= cfg.horizon_seconds, now, gap
            )
            alert_id = firing.get(core.fingerprint(server_id, cfg.key, label))
            if alert_id is None:
                if status != "maintenance" and should_fire(
                    run, cfg.for_seconds, settings.window_tolerance_seconds
                ):
                    assert run is not None
                    trend = pts[-1][2]
                    assert trend is not None and np.isfinite(run.last_value)
                    alert = await core._fire_alert(
                        conn, now, server_id=server_id, hostname=hostname, rule_key=cfg.key,
                        metric=cfg.metric, label=label, severity=cfg.severity,
                        message=cfg.message_uz.format(
                            server=hostname, label=label, value=run.last_value,
                            threshold=cfg.horizon_seconds, baseline=trend.level,
                            slope=trend.slope_pph, eta_min=run.last_value / 60, top="",
                            for_seconds=cfg.for_seconds,
                        ),
                        observed=run.last_value, threshold=cfg.horizon_seconds,
                        first_breach_at=run.start, detector="forecast",
                    )  # fmt: skip
                    if alert:
                        new_alerts.append(alert)
                        result.fired += 1
            elif should_resolve(run, cfg.clear_for_seconds, settings.window_tolerance_seconds):
                await core._resolve_alert(conn, now, alert_id, hostname, cfg.key, label)
                result.resolved += 1
    await core._resolve_stale_alerts(conn, cfg.key, settings, now, result)
