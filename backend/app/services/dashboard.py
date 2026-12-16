"""Read models for the dashboard API (ADR 0010). Raw SQL, no writes, JSON-ready dicts."""

import csv
import json
import logging
import statistics
from collections import defaultdict
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.rules import RulesError, StaticRule, load_rules
from app.core.config import Settings
from app.services import baseline
from app.services.command_types import REGISTRY
from app.services.runtime import db_autoremediation_enabled

RANGES = {"15m": 900, "1h": 3600, "6h": 21600, "24h": 86400}
MAX_POINTS = 240
SPARK_METRICS = {"cpu": "cpu.percent", "mem": "mem.percent", "disk": "disk.used_percent"}
SPARK_POINTS = 30
SPARK_SECONDS = 900
SEV_RANK = {"info": 1, "warning": 2, "critical": 3}


async def rows(conn: AsyncConnection, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(r._mapping) for r in (await conn.execute(text(sql), params)).all()]


async def one(conn: AsyncConnection, sql: str, **params: Any) -> dict[str, Any] | None:
    r = (await conn.execute(text(sql), params)).first()
    return dict(r._mapping) if r else None


# ------------------------------------------------------------------------------- servers


def health_of(status: str, worst_severity: str | None) -> str:
    """healthy | warning | critical | offline | maintenance | unknown."""
    if status in ("offline", "maintenance", "unknown"):
        return status
    if worst_severity == "critical":
        return "critical"
    if worst_severity in ("warning", "info"):
        return "warning"
    return "healthy"


async def _sparks(
    conn: AsyncConnection, now: datetime
) -> tuple[dict[tuple[UUID, str], list[float]], dict[tuple[UUID, str], float]]:
    """Per (server, kind): SPARK_POINTS bucket means over the last 15 min + the latest value.
    kind: cpu / mem / disk (worst mount) / net (rx+tx, all interfaces, bytes/s)."""
    since = now - timedelta(seconds=SPARK_SECONDS)
    data = await rows(
        conn,
        "SELECT server_id, metric, label, ts, value FROM metric_samples WHERE ts > :since "
        "AND metric IN ('cpu.percent', 'mem.percent', 'disk.used_percent', 'net.rx_bps', "
        "'net.tx_bps') ORDER BY ts",
        since=since,
    )
    step = SPARK_SECONDS / SPARK_POINTS
    # (server, kind) -> bucket -> label-key -> [values]
    acc: dict[tuple[UUID, str], dict[int, dict[str, list[float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    latest_by_series: dict[tuple[UUID, str, str], tuple[datetime, float]] = {}
    for r in data:
        kind = (
            "net" if r["metric"].startswith("net.")
            else next(k for k, m in SPARK_METRICS.items() if m == r["metric"])
        )  # fmt: skip
        b = min(int((r["ts"] - since).total_seconds() // step), SPARK_POINTS - 1)
        acc[(r["server_id"], kind)][b][f"{r['metric']}|{r['label']}"].append(r["value"])
        series_key = (r["server_id"], kind, f"{r['metric']}|{r['label']}")
        latest_by_series[series_key] = (r["ts"], r["value"])
    sparks: dict[tuple[UUID, str], list[float]] = {}
    for skey, buckets in acc.items():
        pts: list[float] = []
        for bi in sorted(buckets):
            per_label = [statistics.fmean(v) for v in buckets[bi].values()]
            pts.append(sum(per_label) if skey[1] == "net" else max(per_label))
        sparks[skey] = pts
    latest: dict[tuple[UUID, str], float] = {}
    by_kind: dict[tuple[UUID, str], list[float]] = defaultdict(list)
    for (sid, kind, _), (_, v) in latest_by_series.items():
        by_kind[(sid, kind)].append(v)
    for lkey, vals in by_kind.items():
        latest[lkey] = sum(vals) if lkey[1] == "net" else max(vals)
    return sparks, latest


async def list_servers(conn: AsyncConnection, now: datetime) -> list[dict[str, Any]]:
    servers = await rows(
        conn,
        "SELECT s.id, s.hostname, s.display_name, s.role, s.status, s.last_seen_at, "
        "s.auto_remediation_paused, "
        "(SELECT max(CASE a.severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END) "
        " FROM alerts a WHERE a.server_id = s.id AND a.state = 'firing') AS worst, "
        "(SELECT a.message FROM alerts a WHERE a.server_id = s.id AND a.state = 'firing' "
        " ORDER BY CASE a.severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END DESC, "
        " a.started_at DESC LIMIT 1) AS note, "
        "(SELECT count(*) FROM alerts a WHERE a.server_id = s.id AND a.state = 'firing') "
        " AS firing_alerts "
        "FROM servers s WHERE s.is_active ORDER BY s.hostname",
    )
    sparks, latest = await _sparks(conn, now)
    names = {3: "critical", 2: "warning", 1: "info"}
    out = []
    for s in servers:
        sev = names.get(s.pop("worst") or 0)
        s["health"] = health_of(s["status"], sev)
        s["metrics"] = {
            kind: {"value": latest.get((s["id"], kind)), "spark": sparks.get((s["id"], kind), [])}
            for kind in ("cpu", "mem", "disk", "net")
        }
        out.append(s)
    return out


async def server_detail(
    conn: AsyncConnection, settings: Settings, now: datetime, hostname: str
) -> dict[str, Any] | None:
    srv = await one(
        conn,
        "SELECT id, hostname, display_name, role, os_info, agent_version, status, last_seen_at, "
        "is_active, auto_remediation_paused, auto_remediation_paused_at, "
        "auto_remediation_paused_reason, ip_address::text AS ip_address FROM servers "
        "WHERE hostname = :h",
        h=hostname,
    )
    if srv is None:
        return None
    sid = srv["id"]
    latest = await rows(
        conn,
        "SELECT DISTINCT ON (metric, label) metric, label, ts, value FROM metric_samples "
        "WHERE server_id = :s AND ts > :since ORDER BY metric, label, ts DESC",
        s=sid, since=now - timedelta(minutes=5),
    )  # fmt: skip
    firing = await rows(
        conn,
        "SELECT id, rule_key, metric, label, severity, detector, message, observed_value, "
        "threshold_value, started_at, incident_id FROM alerts "
        "WHERE server_id = :s AND state = 'firing' ORDER BY started_at",
        s=sid,
    )
    incident = await one(
        conn,
        "SELECT id, title, severity, status, detected_at, watch_until FROM incidents "
        "WHERE server_id = :s AND status IN ('open', 'acknowledged', 'mitigating')",
        s=sid,
    )
    srv["worst"] = max((a["severity"] for a in firing), key=lambda x: SEV_RANK[x], default=None)
    srv["health"] = health_of(srv["status"], srv["worst"])
    return {"server": srv, "latest": latest, "firing_alerts": firing, "open_incident": incident}


log = logging.getLogger("aegisnexus.dashboard")
# RULES_FILE is parsed once per (path, mtime): every dial polls /series, no YAML parse per request.
# A broken file is cached as "no rules" too, so it is parsed (and logged) once per file version.
_rules_cache: dict[tuple[str, int], tuple[StaticRule, ...]] = {}


def _cached_rules(path: Path) -> tuple[StaticRule, ...]:
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        key = (str(path), -1)
    if key not in _rules_cache:
        _rules_cache.clear()
        try:
            _rules_cache[key] = tuple(load_rules(path))
        except RulesError as e:
            log.warning("static thresholds unavailable (series API shows none): %s", e)
            _rules_cache[key] = ()
    return _rules_cache[key]


def static_thresholds(settings: Settings, metric: str, label: str) -> list[dict[str, Any]]:
    """The static rules that watch this series (same metric + label_glob match as the analyzer).
    Read-only view of RULES_FILE as it is on disk now; the analyzer loads the file at start, so
    after an edit, restart the analyzer too or the dial shows a threshold not yet enforced.
    A missing or invalid file shows no thresholds and logs one warning per file version."""
    rules = _cached_rules(settings.rules_file)
    return [
        {"rule_key": r.key, "op": r.op, "threshold": r.threshold, "severity": r.severity}
        for r in rules
        if r.metric == metric and fnmatchcase(label, r.label_glob)
    ]


async def series(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    hostname: str,
    metric: str,
    label: str,
    range_key: str,
) -> dict[str, Any] | None:
    sid = await conn.scalar(text("SELECT id FROM servers WHERE hostname = :h"), {"h": hostname})
    if sid is None:
        return None
    span = RANGES[range_key]
    since = now - timedelta(seconds=span)
    step = max(15, span // MAX_POINTS)
    pts = await rows(
        conn,
        "SELECT date_bin(make_interval(secs => :step), ts, TIMESTAMPTZ '2000-01-01') AS ts, "
        "avg(value) AS value FROM metric_samples WHERE server_id = :s AND metric = :m "
        "AND label = :l AND ts > :since GROUP BY 1 ORDER BY 1",
        step=step, s=sid, m=metric, l=label, since=since,
    )  # fmt: skip
    base = await baseline.load_baseline(conn, settings, sid, metric, label)
    points = [
        {"ts": p["ts"], "value": p["value"], "band": baseline.band_json(base, p["ts"])} for p in pts
    ]
    alerts = await rows(
        conn,
        "SELECT id, rule_key, detector, state, severity, started_at, first_breach_at, resolved_at "
        "FROM alerts WHERE server_id = :s AND metric = :m AND label = :l "
        "AND (state = 'firing' OR resolved_at > :since) ORDER BY started_at",
        s=sid, m=metric, l=label, since=since,
    )  # fmt: skip
    out: dict[str, Any] = {
        "hostname": hostname, "metric": metric, "label": label, "range": range_key,
        "step_seconds": step, "points": points, "alerts": alerts,
        # The band is today's baseline projected onto the window, not what it was back then.
        "band": None if base is None else {
            "kind": "current_baseline", "detector": base.detector, "k": base.cfg.k,
            "ready": base.ready, "samples": base.state.main.n,
        },
        "forecast": None,
        "thresholds": static_thresholds(settings, metric, label),
    }  # fmt: skip
    fc = baseline.forecast_config(settings)
    if metric == "disk.used_percent" and fc is not None:
        raw = await rows(
            conn,
            "SELECT ts, value FROM metric_samples WHERE server_id = :s AND metric = :m "
            "AND label = :l AND ts > :since ORDER BY ts",
            s=sid, m=metric, l=label, since=now - timedelta(seconds=fc.window_seconds),
        )  # fmt: skip
        out["forecast"] = baseline.forecast_json([(r["ts"], r["value"]) for r in raw], fc)
    return out


# ----------------------------------------------------------------------------- incidents


async def list_incidents(
    conn: AsyncConnection, status: str | None, hostname: str | None, limit: int
) -> list[dict[str, Any]]:
    return await rows(
        conn,
        "SELECT i.id, s.hostname, i.title, i.severity, i.status, i.detected_at, i.resolved_at, "
        "i.watch_until, (SELECT count(*) FROM alerts a WHERE a.incident_id = i.id) AS alert_count, "
        "(SELECT count(*) FROM actions x WHERE x.incident_id = i.id "
        " AND x.status = 'pending_approval') AS pending_approvals "
        "FROM incidents i JOIN servers s ON s.id = i.server_id "
        "WHERE (CAST(:st AS text) IS NULL OR i.status = :st) "
        "AND (CAST(:h AS text) IS NULL OR s.hostname = :h) "
        "ORDER BY i.detected_at DESC LIMIT :n",
        st=status, h=hostname, n=limit,
    )  # fmt: skip


async def incident_detail(
    conn: AsyncConnection, settings: Settings, now: datetime, incident_id: UUID
) -> dict[str, Any] | None:
    inc = await one(
        conn,
        "SELECT i.id, i.server_id, s.hostname, i.title, i.severity, i.status, i.detected_at, "
        "i.acknowledged_at, i.resolved_at, i.root_cause, i.watch_until "
        "FROM incidents i JOIN servers s ON s.id = i.server_id WHERE i.id = :i",
        i=incident_id,
    )
    if inc is None:
        return None
    alerts = await rows(
        conn,
        "SELECT id, rule_key, metric, label, severity, detector, state, message, observed_value, "
        "threshold_value, first_breach_at, started_at, resolved_at FROM alerts "
        "WHERE incident_id = :i ORDER BY started_at",
        i=incident_id,
    )
    actions = await action_rows(conn, "x.incident_id = :i", i=incident_id)
    # Timeline: the append-only audit trail of the incident, its alerts and its actions.
    alert_ids = [str(a["id"]) for a in alerts]
    action_ids = [str(a["id"]) for a in actions]
    timeline = await rows(
        conn,
        "SELECT id, ts, actor_type, actor_id, action, entity_type, entity_id, details "
        "FROM audit_logs WHERE (entity_type = 'incident' AND entity_id = :iid) "
        "OR (entity_type = 'alert' AND entity_id = ANY(:alerts)) "
        "OR (entity_type = 'action' AND entity_id = ANY(:actions)) ORDER BY ts, id",
        iid=str(incident_id), alerts=alert_ids, actions=action_ids,
    )  # fmt: skip
    primary = alerts[0] if alerts else None
    signal = None
    if primary is not None:
        signal = {
            "metric": primary["metric"], "label": primary["label"],
            "observed": primary["observed_value"], "threshold": primary["threshold_value"],
        }  # fmt: skip
        base = await baseline.load_baseline(
            conn, settings, inc["server_id"], primary["metric"], primary["label"]
        )
        latest = await one(
            conn,
            "SELECT ts, value FROM metric_samples WHERE server_id = :s AND metric = :m "
            "AND label = :l AND ts > :since ORDER BY ts DESC LIMIT 1",
            s=inc["server_id"], m=primary["metric"], l=primary["label"],
            since=now - timedelta(minutes=10),
        )  # fmt: skip
        if base is not None and base.ready and latest is not None:
            exp, sigma = base.expected_at(latest["ts"])
            signal |= {"current": latest["value"], "expected": exp, "sigma": sigma,
                       "deviation_sigma": (latest["value"] - exp) / sigma}  # fmt: skip
    return {
        "incident": inc, "alerts": alerts, "actions": actions, "timeline": timeline,
        "signal": signal, "protections": await protections(conn, settings, now, inc["server_id"]),
    }  # fmt: skip


# ------------------------------------------------------------------------------- actions

_ACTION_COLS = (
    "x.id, x.incident_id, x.server_id, s.hostname, p.key AS playbook_key, p.name AS playbook_name, "
    "x.risk_level, x.status, x.phase, x.dry_run, x.requested_at, x.started_at, x.finished_at, "
    "x.approval_expires_at, x.decided_by, x.reason, x.error, x.post_check_passed, x.steps"
)


async def action_rows(
    conn: AsyncConnection, where: str = "true", limit: int = 100, **params: Any
) -> list[dict[str, Any]]:
    return await rows(
        conn,
        f"SELECT {_ACTION_COLS} FROM actions x JOIN playbooks p ON p.id = x.playbook_id "
        f"JOIN servers s ON s.id = x.server_id WHERE {where} "
        "ORDER BY x.requested_at DESC LIMIT :limit",
        limit=limit, **params,
    )  # fmt: skip


def _loads(value: Any) -> Any:
    """Command output is stored as JSON text; hand the dashboard real JSON (text stays text)."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


async def action_detail(conn: AsyncConnection, action_id: UUID) -> dict[str, Any] | None:
    found = await action_rows(conn, "x.id = :i", limit=1, i=action_id)
    if not found:
        return None
    extra = await one(
        conn,
        "SELECT plan, post_check, output, approval_text FROM actions WHERE id = :i",
        i=action_id,
    )
    assert extra is not None
    output = extra["output"]
    parsed = None
    if output:
        try:
            parsed = json.loads(output)
        except ValueError:
            parsed = None
    plan = [
        e | {"output": _loads(e.get("output"))} if isinstance(e, dict) else e
        for e in (extra["plan"] or [])
    ]
    return found[0] | {
        "plan": plan, "post_check": extra["post_check"],
        "output": (output or "")[:8000] or None, "output_json": parsed,
        "approval_text": extra["approval_text"],
    }  # fmt: skip


# ---------------------------------------------------------------------------- playbooks


async def list_playbooks(conn: AsyncConnection) -> list[dict[str, Any]]:
    return await rows(
        conn,
        "SELECT p.key, p.name, p.description, p.risk_level, p.version, p.enabled, p.definition, "
        "(SELECT count(*) FROM actions x WHERE x.playbook_id = p.id "
        " AND x.requested_at > now() - interval '24 hours') AS runs_24h, "
        "(SELECT count(*) FROM actions x WHERE x.playbook_id = p.id "
        " AND x.status = 'succeeded' AND x.requested_at > now() - interval '24 hours') "
        " AS succeeded_24h FROM playbooks p ORDER BY p.key",
    )


# -------------------------------------------------------------------------- protections


async def protections(
    conn: AsyncConnection, settings: Settings, now: datetime, server_id: UUID | None = None
) -> dict[str, Any]:
    db_on = await db_autoremediation_enabled(conn)
    cond = "AND s.id = :sid" if server_id else ""
    params: dict[str, Any] = {"sid": server_id} if server_id else {}
    breakers = await rows(
        conn,
        "SELECT s.hostname, s.auto_remediation_paused AS paused, "
        "s.auto_remediation_paused_reason AS reason, s.auto_remediation_paused_at AS paused_at "
        f"FROM servers s WHERE s.is_active {cond} ORDER BY s.hostname",
        **params,
    )
    # Cooldown left per server = max over playbooks of (cooldown - time since its last real run).
    cooldowns = await rows(
        conn,
        "SELECT s.hostname, max(GREATEST(0, (p.definition->>'cooldown_seconds')::float "
        " - EXTRACT(EPOCH FROM (:now - x.requested_at)))) AS remaining_s "
        "FROM actions x JOIN playbooks p ON p.id = x.playbook_id "
        "JOIN servers s ON s.id = x.server_id "
        f"WHERE x.status NOT IN ('skipped', 'rejected', 'expired') {cond} "
        "GROUP BY s.hostname",
        now=now, **params,
    )  # fmt: skip
    cd = {c["hostname"]: c["remaining_s"] for c in cooldowns}
    for b in breakers:
        b["cooldown_remaining_s"] = cd.get(b["hostname"], 0) or 0
    return {
        "autoremediation": {
            "env_enabled": settings.autoremediation_enabled, "db_enabled": db_on,
            "effective": settings.autoremediation_enabled and db_on,
        },
        "circuit_breaker_threshold": settings.circuit_breaker_threshold,
        "servers": breakers,
        # What the backend may ask for at all; each agent narrows this with its own agent.yml
        # policy, which the agent does not report (see ADR 0010 / Suggestions).
        "backend_command_types": sorted(REGISTRY),
    }  # fmt: skip


# --------------------------------------------------------------------------- experiments


def _num(v: str) -> float | None:
    try:
        return float(v) if v != "" else None
    except ValueError:
        return None


def _csv_metrics(path: Path) -> dict[str, Any] | None:
    """Headline numbers of one committed results.csv (injection rows only)."""
    try:
        with path.open(newline="", encoding="utf-8") as f:
            inj = [r for r in csv.DictReader(f) if r.get("row_type") == "injection"]
    except (OSError, csv.Error):
        return None
    if not inj:
        return None
    pos = [r for r in inj if r.get("negative") != "1"]

    def rate(sub: list[dict[str, str]]) -> dict[str, int]:
        return {"n": len(sub), "detected": sum(1 for r in sub if r.get("detected") == "1")}

    mttd = [
        x for r in pos if r.get("detected") == "1" and (x := _num(r.get("mttd_s", ""))) is not None
    ]
    mttr = [x for r in pos if (x := _num(r.get("mttr_s", ""))) is not None]
    return {
        "injections": len(inj), "mode": inj[0].get("mode"),
        "obvious": rate([r for r in pos if r.get("subtle") != "1"]),
        "subtle": rate([r for r in pos if r.get("subtle") == "1"]),
        "mttd_median_s": statistics.median(mttd) if mttd else None,
        "mttr_median_s": statistics.median(mttr) if mttr else None,
        "mttr_n": len(mttr),
    }  # fmt: skip


def list_experiments(settings: Settings) -> list[dict[str, Any]]:
    root = settings.experiments_results_dir
    if not root.is_dir():
        return []
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        item: dict[str, Any] = {
            "name": d.name,
            "files": sorted(f.name for f in d.iterdir() if f.is_file())[:50],
            "has_summary": (d / "summary.md").is_file(),
            "metrics": None,
        }
        csv_path = d / "results.csv"
        if csv_path.is_file():
            item["metrics"] = _csv_metrics(csv_path)
        results_json = d / "results.json"
        if item["metrics"] is None and results_json.is_file():
            try:
                raw = json.loads(results_json.read_text(encoding="utf-8"))
                item["metrics"] = {
                    k: raw[k] for k in ("injections", "alerts_by_detector") if k in raw
                }
            except (OSError, ValueError):
                pass
        out.append(item)
    return out


def experiment_summary(settings: Settings, name: str) -> str | None:
    """summary.md of a listed run (the name must be one of the directories: no path traversal)."""
    known = {e["name"] for e in list_experiments(settings) if e["has_summary"]}
    if name not in known:
        return None
    return (settings.experiments_results_dir / name / "summary.md").read_text(encoding="utf-8")


# The KPI runs are PINNED, never "the newest": the headline numbers (incl. `recall_subtle_static`)
# are the official Stage 7 static-only baseline (thesis 7). Later re-runs (e.g. baseline-*-wsl2, run
# with the adaptive detector on) are listed under /experiments but never replace these.
KPI_DETECTION_RUN = "baseline-detection-01a22a70"
KPI_FULL_RUN = "baseline-full-01a22d68"


def kpis(experiments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Headline KPIs from the pinned, committed Stage 7 baseline runs. These are measured, finished
    experiments (not live statistics); `source` names the run. A missing run yields no KPI."""

    def pinned(name: str) -> dict[str, Any] | None:
        return next((e for e in experiments if e["name"] == name and e["metrics"]), None)

    out: list[dict[str, Any]] = []
    det, full = pinned(KPI_DETECTION_RUN), pinned(KPI_FULL_RUN)
    if det:
        m = det["metrics"]
        out.append({"key": "mttd_median_s", "value": m["mttd_median_s"], "unit": "s",
                    "source": det["name"]})  # fmt: skip
        out.append({"key": "recall_obvious", "value": m["obvious"], "unit": "detected/n",
                    "source": det["name"]})  # fmt: skip
        out.append({"key": "recall_subtle_static", "value": m["subtle"], "unit": "detected/n",
                    "source": det["name"]})  # fmt: skip
    if full:
        m = full["metrics"]
        out.append({"key": "mttr_median_s", "value": m["mttr_median_s"], "unit": "s",
                    "source": full["name"]})  # fmt: skip
    return out


async def overview(conn: AsyncConnection, settings: Settings, now: datetime) -> dict[str, Any]:
    servers = await list_servers(conn, now)
    fleet: dict[str, int] = defaultdict(int)
    for s in servers:
        fleet[s["health"]] += 1
    last_seen = max((s["last_seen_at"] for s in servers if s["last_seen_at"]), default=None)
    pending = await action_rows(conn, "x.status = 'pending_approval'", limit=50)
    # per status, not "newest 50 then filter": an incident open for hours must not fall off behind
    # newer resolved ones (at most one open incident per server, so 50 per status is never a cut)
    active = [
        i
        for st in ("open", "acknowledged", "mitigating")
        for i in await list_incidents(conn, st, None, 50)
    ]
    active.sort(key=lambda i: i["detected_at"], reverse=True)
    prot = await protections(conn, settings, now)
    exps = list_experiments(settings)
    return {
        "generated_at": now,
        "fleet": {"total": len(servers), **{k: fleet.get(k, 0) for k in
                  ("healthy", "warning", "critical", "offline", "maintenance", "unknown")}},
        "last_data_age_s": (now - last_seen).total_seconds() if last_seen else None,
        "active_incidents": active,
        "pending_approvals": pending,
        "autoremediation": prot["autoremediation"],
        "kpis": kpis(exps),
    }  # fmt: skip
