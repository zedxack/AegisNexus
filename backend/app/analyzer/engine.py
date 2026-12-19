"""One evaluation cycle: rules -> alerts -> incidents -> notification outbox -> audit log.

Everything of a cycle runs in ONE transaction, using the cycle's ``now`` for all timestamps, so a
failure leaves no half-applied state and tests can drive the clock explicitly.
"""

import hashlib
import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.analyzer import messages
from app.analyzer.adaptive.config import AdaptiveConfig
from app.analyzer.rules import HEARTBEAT_RULE_KEY, StaticRule
from app.analyzer.window import should_fire, should_resolve, trailing_run
from app.core.config import Settings

if TYPE_CHECKING:
    from app.analyzer.ml.config import ForecastConfig
    from app.analyzer.ml.runner import MlRuntime

log = logging.getLogger("aegisnexus.analyzer")

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
OPEN_STATUSES = "('open', 'acknowledged', 'mitigating')"


def fingerprint(server_id: UUID | str, rule_key: str, label: str) -> str:
    return hashlib.sha256(f"{server_id}|{rule_key}|{label}".encode()).hexdigest()


@dataclass
class NewAlert:
    id: UUID
    server_id: UUID
    hostname: str
    severity: str
    message: str
    started_at: datetime


@dataclass
class CycleResult:
    fired: int = 0
    resolved: int = 0
    incidents_opened: int = 0
    incidents_escalated: int = 0
    incidents_resolved: int = 0

    def __bool__(self) -> bool:
        return any(vars(self).values())


async def audit(
    conn: AsyncConnection,
    now: datetime,
    action: str,
    entity_type: str,
    entity_id: object,
    details: dict[str, Any],
) -> None:
    await conn.execute(
        text(
            "INSERT INTO audit_logs (ts, actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES (:ts, 'system', 'analyzer', :a, :et, :eid, CAST(:d AS jsonb))"
        ),
        {
            "ts": now,
            "a": action,
            "et": entity_type,
            "eid": str(entity_id),
            "d": json.dumps(details, default=str),
        },
    )


async def enqueue_notification(
    conn: AsyncConnection, settings: Settings, now: datetime, kind: str, payload: dict[str, Any]
) -> None:
    await conn.execute(
        text(
            "INSERT INTO notifications (channel, recipient, kind, payload, status, "
            "next_attempt_at, created_at) VALUES ('telegram', :r, :k, CAST(:p AS jsonb), "
            "'pending', :now, :now)"
        ),
        {"r": settings.telegram_chat_id, "k": kind, "p": json.dumps(payload), "now": now},
    )


# --------------------------------------------------------------------------- alerts


async def _fire_alert(
    conn: AsyncConnection,
    now: datetime,
    *,
    server_id: UUID,
    hostname: str,
    rule_key: str,
    metric: str,
    label: str,
    severity: str,
    message: str,
    observed: float,
    threshold: float | None,
    first_breach_at: datetime,
    detector: str = "static",
) -> NewAlert | None:
    """Insert a firing alert; None when one with the same fingerprint is already firing (dedup,
    enforced by the partial unique index)."""
    row = (
        await conn.execute(
            text(
                "INSERT INTO alerts (server_id, rule_key, metric, label, severity, detector, "
                "state, message, observed_value, threshold_value, fingerprint, started_at, "
                "first_breach_at) VALUES (:sid, :rk, :m, :l, :sev, :det, 'firing', :msg, "
                ":obs, :thr, :fp, :now, :fb) "
                "ON CONFLICT (fingerprint) WHERE state = 'firing' DO NOTHING RETURNING id"
            ),
            {
                "sid": server_id,
                "rk": rule_key,
                "m": metric,
                "l": label,
                "sev": severity,
                "det": detector,
                "msg": message,
                "obs": observed,
                "thr": threshold,
                "fp": fingerprint(server_id, rule_key, label),
                "now": now,
                "fb": first_breach_at,
            },
        )
    ).first()
    if row is None:
        return None
    await audit(
        conn,
        now,
        "alert.firing",
        "alert",
        row.id,
        {
            "hostname": hostname,
            "rule": rule_key,
            "label": label,
            "severity": severity,
            "detector": detector,
            "message": message,
            "observed": observed,
            "first_breach_at": first_breach_at,
        },
    )
    return NewAlert(row.id, server_id, hostname, severity, message, now)


async def _resolve_alert(
    conn: AsyncConnection,
    now: datetime,
    alert_id: UUID,
    hostname: str,
    rule_key: str,
    label: str,
    reason: str | None = None,
) -> None:
    await conn.execute(
        text("UPDATE alerts SET state = 'resolved', resolved_at = :now WHERE id = :id"),
        {"id": alert_id, "now": now},
    )
    await audit(
        conn,
        now,
        "alert.resolved",
        "alert",
        alert_id,
        {"hostname": hostname, "rule": rule_key, "label": label}
        | ({"reason": reason} if reason else {}),
    )


async def _resolve_stale_alerts(
    conn: AsyncConnection,
    rule_key: str,
    settings: Settings,
    now: datetime,
    result: CycleResult,
) -> None:
    """Resolve firing alerts of this rule whose series has had NO samples for longer than
    `stale_alert_seconds` while the server itself is online (so the heartbeat rule does not cover
    it): e.g. a disk mount or service that disappeared from the agent's report. Otherwise such an
    alert would stay firing forever, because missing data never resolves anything."""
    cutoff = now - timedelta(seconds=settings.stale_alert_seconds)
    rows = await conn.execute(
        text(
            "SELECT a.id, a.label, s.hostname FROM alerts a JOIN servers s ON s.id = a.server_id "
            "WHERE a.rule_key = :rk AND a.state = 'firing' AND s.is_active "
            "AND s.status = 'online' AND a.started_at < :cutoff AND NOT EXISTS ("
            "  SELECT 1 FROM metric_samples m WHERE m.server_id = a.server_id "
            "  AND m.metric = a.metric AND m.label = a.label AND m.ts >= :cutoff)"
        ),
        {"rk": rule_key, "cutoff": cutoff},
    )
    for r in rows.all():
        await _resolve_alert(conn, now, r.id, r.hostname, rule_key, r.label, reason="no_data")
        result.resolved += 1


async def _firing_by_fingerprint(conn: AsyncConnection, rule_key: str) -> dict[str, UUID]:
    rows = await conn.execute(
        text("SELECT fingerprint, id FROM alerts WHERE rule_key = :rk AND state = 'firing'"),
        {"rk": rule_key},
    )
    return {r.fingerprint: r.id for r in rows}


async def _evaluate_rule(
    conn: AsyncConnection,
    rule: StaticRule,
    settings: Settings,
    now: datetime,
    new_alerts: list[NewAlert],
    result: CycleResult,
) -> None:
    gap = settings.sample_gap_seconds
    since = now - timedelta(seconds=max(rule.for_seconds, rule.clear_for_seconds) + 2 * gap)
    rows = await conn.execute(
        text(
            "SELECT m.server_id, s.hostname, s.status, m.label, m.ts, m.value "
            "FROM metric_samples m JOIN servers s ON s.id = m.server_id "
            "WHERE s.is_active AND m.metric = :metric AND m.ts >= :since "
            "ORDER BY m.server_id, m.label, m.ts"
        ),
        {"metric": rule.metric, "since": since},
    )
    series: dict[tuple[UUID, str, str, str], list[tuple[datetime, float]]] = defaultdict(list)
    for r in rows:
        if fnmatchcase(r.label, rule.label_glob):
            series[(r.server_id, r.hostname, r.status, r.label)].append((r.ts, r.value))

    firing = await _firing_by_fingerprint(conn, rule.key)
    for (server_id, hostname, status, label), samples in series.items():
        run = trailing_run(samples, rule.breaches, now, gap)
        alert_id = firing.get(fingerprint(server_id, rule.key, label))
        if alert_id is None:
            # Servers in maintenance are expected to misbehave: do not open new alerts.
            if status != "maintenance" and should_fire(
                run, rule.for_seconds, settings.window_tolerance_seconds
            ):
                assert run is not None
                alert = await _fire_alert(
                    conn,
                    now,
                    server_id=server_id,
                    hostname=hostname,
                    rule_key=rule.key,
                    metric=rule.metric,
                    label=label,
                    severity=rule.severity,
                    message=rule.render(hostname, label, run.last_value),
                    observed=run.last_value,
                    threshold=rule.threshold,
                    first_breach_at=run.start,
                )
                if alert:
                    new_alerts.append(alert)
                    result.fired += 1
        elif should_resolve(run, rule.clear_for_seconds, settings.window_tolerance_seconds):
            await _resolve_alert(conn, now, alert_id, hostname, rule.key, label)
            result.resolved += 1
    await _resolve_stale_alerts(conn, rule.key, settings, now, result)


async def _evaluate_heartbeat(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    new_alerts: list[NewAlert],
    result: CycleResult,
) -> None:
    """Built-in rule: server status offline => critical `server_offline`; resolved as soon as the
    server is online again (the offline threshold itself is the hysteresis)."""
    firing = await _firing_by_fingerprint(conn, HEARTBEAT_RULE_KEY)
    servers = await conn.execute(
        text("SELECT id, hostname, status, is_active, last_seen_at FROM servers")
    )
    for s in servers:
        alert_id = firing.get(fingerprint(s.id, HEARTBEAT_RULE_KEY, ""))
        if alert_id is None:
            if s.is_active and s.status == "offline":
                silent = (now - s.last_seen_at).total_seconds() if s.last_seen_at else 0.0
                alert = await _fire_alert(
                    conn,
                    now,
                    server_id=s.id,
                    hostname=s.hostname,
                    rule_key=HEARTBEAT_RULE_KEY,
                    metric="heartbeat",
                    label="",
                    severity="critical",
                    message=f"Server aloqada emas ({messages.fmt_duration(silent)} dan beri)",
                    observed=silent,
                    threshold=settings.offline_after_seconds,
                    first_breach_at=s.last_seen_at or now,
                )
                if alert:
                    new_alerts.append(alert)
                    result.fired += 1
        elif s.status == "online" or not s.is_active:
            await _resolve_alert(conn, now, alert_id, s.hostname, HEARTBEAT_RULE_KEY, "")
            result.resolved += 1


# ------------------------------------------------------------------------- incidents


async def _attach_to_incident(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    alert: NewAlert,
    result: CycleResult,
) -> None:
    """Join the server's open incident or open a new one; escalate its severity if needed."""
    inc = (
        await conn.execute(
            text(
                f"SELECT id, severity FROM incidents WHERE server_id = :sid "
                f"AND status IN {OPEN_STATUSES} FOR UPDATE"
            ),
            {"sid": alert.server_id},
        )
    ).first()
    if inc is None:
        incident_id = (
            await conn.execute(
                text(
                    "INSERT INTO incidents (server_id, title, severity, status, detected_at) "
                    "VALUES (:sid, :t, :sev, 'open', :at) RETURNING id"
                ),
                {
                    "sid": alert.server_id,
                    "t": alert.message,
                    "sev": alert.severity,
                    "at": alert.started_at,
                },
            )
        ).scalar_one()
        await audit(
            conn,
            now,
            "incident.opened",
            "incident",
            incident_id,
            {"hostname": alert.hostname, "severity": alert.severity, "title": alert.message},
        )
        sid = messages.short_id(incident_id)
        await enqueue_notification(
            conn,
            settings,
            now,
            "incident_opened",
            {
                "text": messages.incident_opened(
                    alert.severity, alert.hostname, alert.message, sid
                ),
                "incident_id": str(incident_id),
                "short_id": sid,
                "hostname": alert.hostname,
                "severity": alert.severity,
            },
        )
        result.incidents_opened += 1
    else:
        incident_id = inc.id
        if SEVERITY_RANK[alert.severity] > SEVERITY_RANK[inc.severity]:
            await conn.execute(
                text("UPDATE incidents SET severity = :sev, updated_at = :now WHERE id = :id"),
                {"sev": alert.severity, "now": now, "id": incident_id},
            )
            await audit(
                conn,
                now,
                "incident.escalated",
                "incident",
                incident_id,
                {"hostname": alert.hostname, "from": inc.severity, "to": alert.severity},
            )
            sid = messages.short_id(incident_id)
            await enqueue_notification(
                conn,
                settings,
                now,
                "incident_escalated",
                {
                    "text": messages.incident_escalated(
                        alert.severity, alert.hostname, alert.message, sid
                    ),
                    "incident_id": str(incident_id),
                    "short_id": sid,
                    "hostname": alert.hostname,
                    "severity": alert.severity,
                },
            )
            result.incidents_escalated += 1
    await conn.execute(
        text("UPDATE alerts SET incident_id = :iid WHERE id = :id"),
        {"iid": incident_id, "id": alert.id},
    )


async def _resolve_quiet_incidents(
    conn: AsyncConnection, settings: Settings, now: datetime, result: CycleResult
) -> None:
    """Incident -> resolved once ALL its alerts are resolved and the last one was resolved at
    least `incident_resolve_after_seconds` ago. resolved_at = the moment the last alert
    cleared (the real end of the problem), not the end of the quiet period."""
    rows = await conn.execute(
        text(
            f"""
            SELECT i.id, i.detected_at, s.hostname, max(a.resolved_at) AS cleared_at
              FROM incidents i
              JOIN servers s ON s.id = i.server_id
              JOIN alerts a ON a.incident_id = i.id
             WHERE i.status IN {OPEN_STATUSES}
             GROUP BY i.id, i.detected_at, s.hostname
            HAVING bool_and(a.state = 'resolved')
               AND max(a.resolved_at) <= :cutoff
            """
        ),
        {"cutoff": now - timedelta(seconds=settings.incident_resolve_after_seconds)},
    )
    for r in rows.all():
        await conn.execute(
            text(
                "UPDATE incidents SET status = 'resolved', resolved_at = :ra, updated_at = :now "
                "WHERE id = :id"
            ),
            {"ra": r.cleared_at, "now": now, "id": r.id},
        )
        duration = (r.cleared_at - r.detected_at).total_seconds()
        # Was the alert that cleared last closed because its data vanished (not because the
        # metric recovered)? Then the notification must not claim a confirmed recovery.
        no_data = await conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM alerts a JOIN audit_logs l "
                "ON l.entity_type = 'alert' AND l.entity_id = a.id::text "
                "AND l.action = 'alert.resolved' "
                "WHERE a.incident_id = :id AND a.resolved_at = :ra "
                "AND l.details->>'reason' = 'no_data')"
            ),
            {"id": r.id, "ra": r.cleared_at},
        )
        reason = "no_data" if no_data else None
        await audit(
            conn,
            now,
            "incident.resolved",
            "incident",
            r.id,
            {"hostname": r.hostname, "duration_seconds": duration}
            | ({"reason": reason} if reason else {}),
        )
        sid = messages.short_id(r.id)
        await enqueue_notification(
            conn,
            settings,
            now,
            "incident_resolved",
            {
                "text": messages.incident_resolved(r.hostname, duration, sid, reason),
                "incident_id": str(r.id),
                "short_id": sid,
                "hostname": r.hostname,
                "duration_seconds": duration,
                "reason": reason,
            },
        )
        result.incidents_resolved += 1


# ------------------------------------------------------------------------------ cycle


async def run_cycle(
    engine: AsyncEngine,
    rules: list[StaticRule],
    settings: Settings,
    now: datetime | None = None,
    adaptive: "AdaptiveConfig | None" = None,
    ml: "MlRuntime | None" = None,
    forecast: "ForecastConfig | None" = None,
) -> CycleResult:
    now = now or datetime.now(UTC)
    result = CycleResult()
    new_alerts: list[NewAlert] = []
    async with engine.begin() as conn:
        for rule in rules:
            await _evaluate_rule(conn, rule, settings, now, new_alerts, result)
        if adaptive is not None:
            # Imported here: the runner reuses this module's alert helpers (circular otherwise).
            from app.analyzer.adaptive.runner import run_adaptive

            await run_adaptive(conn, adaptive, settings, now, new_alerts, result)
        if ml is not None:
            from app.analyzer.ml.runner import run_ml

            await run_ml(conn, ml, settings, now, new_alerts, result)
        if forecast is not None:
            from app.analyzer.ml.forecast_runner import run_forecast

            await run_forecast(conn, forecast, settings, now, new_alerts, result)
        await _evaluate_heartbeat(conn, settings, now, new_alerts, result)
        # Most severe first, so one cycle opens ONE incident at the right severity instead of
        # opening a warning and immediately escalating it.
        new_alerts.sort(key=lambda a: -SEVERITY_RANK[a.severity])
        for alert in new_alerts:
            await _attach_to_incident(conn, settings, now, alert, result)
        await _resolve_quiet_incidents(conn, settings, now, result)
    return result
