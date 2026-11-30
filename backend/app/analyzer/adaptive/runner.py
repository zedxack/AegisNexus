"""One adaptive evaluation pass inside the analyzer's cycle transaction.

Per detector: load persisted state -> feed every NEW sample (ts > state.last_ts) through the pure
``step`` -> open/resolve alerts with the same dedup (fingerprint), hysteresis (clear_for_seconds)
and incident logic as static rules -> persist state. Alert actions only happen for samples fresh
enough to be "now" (a back-fill after downtime only trains the baseline).
"""

import logging
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer import engine as core
from app.analyzer.adaptive.config import AdaptiveConfig
from app.analyzer.adaptive.detectors import DetectorConfig, SeriesState, signature, step
from app.analyzer.adaptive.store import SeriesKey, clear_states, load_states, save_states
from app.core.config import Settings

log = logging.getLogger("aegisnexus.analyzer.adaptive")

DETECTOR_NAME = "adaptive"  # alerts.detector


async def run_adaptive(
    conn: AsyncConnection,
    cfg: AdaptiveConfig,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    for det in cfg.enabled():
        # Savepoint + catch: a bug or bad state row in ONE adaptive detector must never roll back
        # the cycle and silence the static rules (and the other detectors).
        try:
            async with conn.begin_nested():
                await _run_detector(
                    conn, det, cfg.max_freeze_seconds, settings, now, new_alerts, result
                )
                await core._resolve_stale_alerts(conn, det.key, settings, now, result)
        except Exception:
            log.exception(
                "adaptive detector %s failed this cycle; static rules unaffected", det.key
            )


async def fetch_samples(
    conn: AsyncConnection, det: DetectorConfig, since: datetime, until: datetime | None = None
) -> dict[SeriesKey, tuple[str, str, list[tuple[datetime, float]]]]:
    """New samples per series: {(server_id, label): (hostname, status, [(ts, value)])}."""
    rows = await conn.execute(
        text(
            "SELECT m.server_id, s.hostname, s.status, m.label, m.ts, m.value "
            "FROM metric_samples m JOIN servers s ON s.id = m.server_id "
            "WHERE s.is_active AND m.metric = :metric AND m.ts > :since "
            "AND (CAST(:until AS timestamptz) IS NULL OR m.ts <= :until) "
            "ORDER BY m.server_id, m.label, m.ts"
        ),
        {"metric": det.metric, "since": since, "until": until},
    )
    out: dict[SeriesKey, tuple[str, str, list[tuple[datetime, float]]]] = {}
    for r in rows:
        if not fnmatchcase(r.label, det.label_glob):
            continue
        entry = out.setdefault((r.server_id, r.label), (r.hostname, r.status, []))
        entry[2].append((r.ts, r.value))
    return out


async def _run_detector(
    conn: AsyncConnection,
    det: DetectorConfig,
    max_freeze: float,
    settings: Settings,
    now: datetime,
    new_alerts: list[core.NewAlert],
    result: core.CycleResult,
) -> None:
    sig = signature(det)
    states = await load_states(conn, det.key, det.metric, sig)
    last_known = [s.last_ts for s in states.values() if s.last_ts is not None]
    # Known series continue where they stopped; with no state at all, back-fill a bounded history.
    since = (
        min(last_known)
        if last_known
        else now - timedelta(seconds=settings.adaptive_backfill_seconds)
    )
    since = max(since, now - timedelta(seconds=settings.adaptive_backfill_seconds))
    samples = await fetch_samples(conn, det, since)
    firing = await core._firing_by_fingerprint(conn, det.key)
    gap = settings.sample_gap_seconds
    touched: dict[SeriesKey, SeriesState] = {}

    for key, (hostname, status, series) in samples.items():
        server_id, label = key
        st = states.get(key)
        if st is None:
            st = SeriesState(sig=sig)
        fp = core.fingerprint(server_id, det.key, label)
        alert_id: UUID | None = firing.get(fp)
        changed = False
        for ts, value in series:
            if st.last_ts is not None and ts <= st.last_ts:
                continue
            # A maintenance window is expected to misbehave: never learn from it.
            hold = alert_id is not None or status == "maintenance"
            verdict = step(
                det, st, ts, value, alert_firing=hold, max_gap=gap, max_freeze=max_freeze
            )
            changed = True
            if verdict is None or (now - ts).total_seconds() > gap:
                continue  # historic sample: trains the baseline only
            if alert_id is None:
                if status != "maintenance" and st.run.fires(
                    det.for_seconds, settings.window_tolerance_seconds
                ):
                    assert st.run.start is not None
                    alert = await core._fire_alert(
                        conn,
                        now,
                        server_id=server_id,
                        hostname=hostname,
                        rule_key=det.key,
                        metric=det.metric,
                        label=label,
                        severity=det.severity,
                        message=det.render(
                            hostname, label, verdict.value, verdict.baseline, verdict.threshold
                        ),
                        observed=verdict.value,
                        threshold=verdict.threshold,
                        first_breach_at=st.run.start,
                        detector=DETECTOR_NAME,
                    )
                    if alert:
                        new_alerts.append(alert)
                        result.fired += 1
                        alert_id = alert.id
            elif st.run.clears(det.clear_for_seconds, settings.window_tolerance_seconds):
                await core._resolve_alert(conn, now, alert_id, hostname, det.key, label)
                result.resolved += 1
                alert_id = None
        if changed:
            touched[key] = st
    await save_states(conn, det.key, det.metric, now, touched)


async def rebuild_state(
    conn: AsyncConnection,
    det: DetectorConfig,
    max_freeze: float,
    settings: Settings,
    now: datetime,
    hours: float,
) -> dict[SeriesKey, SeriesState]:
    """Recompute a detector's state from metric_samples history (no alerts are touched).
    History that contained faults is handled by the anti-poisoning freeze, not by looking at
    the alerts table. Returns the new states (already persisted)."""
    await clear_states(conn, det.key)
    sig = signature(det)
    samples = await fetch_samples(conn, det, now - timedelta(hours=hours), now)
    out: dict[SeriesKey, SeriesState] = {}
    for key, (_, _status, series) in samples.items():
        st = SeriesState(sig=sig)
        for ts, value in series:
            step(det, st, ts, value, alert_firing=False, max_gap=settings.sample_gap_seconds,
                 max_freeze=max_freeze)  # fmt: skip
        out[key] = st
    await save_states(conn, det.key, det.metric, now, out)
    return out
