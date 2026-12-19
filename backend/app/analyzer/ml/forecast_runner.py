"""Disk forecast evaluation inside the analyzer's transaction."""

import logging
from datetime import datetime, timedelta
from fnmatch import fnmatchcase

import numpy as np
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer import engine as core
from app.analyzer.ml.config import ForecastConfig
from app.analyzer.ml.forecast import forecast_series
from app.analyzer.ml.runtime_data import SAMPLE_INTERVAL, evidence_tail, fetch_series
from app.analyzer.window import should_fire, should_resolve, trailing_run
from app.core.config import Settings

log = logging.getLogger("aegisnexus.analyzer.ml")


async def run_forecast(
    conn: AsyncConnection,
    cfg: ForecastConfig,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    forecast_alerts: list[core.NewAlert] = []
    forecast_result = core.CycleResult()
    try:
        async with conn.begin_nested():
            await _run_forecast(conn, cfg, settings, now, forecast_alerts, forecast_result)
    except Exception:
        log.exception("disk_forecast failed this cycle; static rules unaffected")
        return
    # The caller can only attach alerts whose insert survived the savepoint.
    new_alerts.extend(forecast_alerts)
    result.fired += forecast_result.fired
    result.resolved += forecast_result.resolved


async def _run_forecast(
    conn: AsyncConnection,
    cfg: ForecastConfig,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    gap = settings.sample_gap_seconds
    tail = evidence_tail(cfg.for_seconds, cfg.clear_for_seconds, gap)
    lookback = cfg.window_seconds + tail * SAMPLE_INTERVAL + gap
    meta, data = await fetch_series(conn, {cfg.metric}, now - timedelta(seconds=lookback))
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
