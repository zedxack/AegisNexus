"""Stage 10a: the read API against real rows (servers, samples, adaptive state, incidents)."""

import csv
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.analyzer.adaptive.detectors import SeriesState, signature
from app.analyzer.adaptive.ewma import Ewma
from app.analyzer.adaptive.store import save_states
from app.core.config import get_settings
from app.services import baseline
from app.services.dashboard import list_experiments
from tests.api_helpers import logged_in
from tests.helpers import add_samples
from tests.responder_helpers import add_alert, add_server, install_playbook, settings_for, utcnow
from tests.test_control_api import pending
from tests.test_responder import L3


async def fleet(engine: AsyncEngine) -> dict[str, Any]:
    """web-01 healthy, db-01 warning (memory drifting, open incident), file-01 offline."""
    now = utcnow()
    async with engine.begin() as conn:
        web = await add_server(conn, "web-01", "web")
        db = await add_server(conn, "db-01", "db")
        await add_server(conn, "file-01", "file", status="offline")
        await add_samples(conn, web, "cpu.percent", [30.0] * 40, end=now)
        await add_samples(conn, db, "mem.percent", [53.0] * 30 + [60, 66, 70, 74], end=now)
        await add_samples(conn, db, "cpu.percent", [20.0] * 34, end=now)
        await add_samples(conn, db, "disk.used_percent", [40.0] * 34, end=now, label="/")
        await add_samples(conn, db, "disk.used_percent", [10.0] * 34, end=now, label="/boot")
        await add_samples(conn, db, "net.rx_bps", [1000.0] * 34, end=now, label="eth0")
        await add_samples(conn, db, "net.tx_bps", [500.0] * 34, end=now, label="eth0")
        aid, iid = await add_alert(conn, db, "mem_anomaly", "", "warning", now=now)
        await conn.execute(
            text(
                "UPDATE alerts SET metric = 'mem.percent', detector = 'adaptive', "
                "observed_value = 74, threshold_value = 61 WHERE id = :a"
            ),
            {"a": aid},
        )
        await seed_baseline(conn, db, now)
    return {"web": web, "db": db, "incident": iid, "alert": aid, "now": now}


async def seed_baseline(conn: AsyncConnection, server_id: Any, now: Any) -> None:
    cfg = baseline.ewma_detector_for(get_settings(), "mem.percent")
    assert cfg is not None
    st = SeriesState()
    st.main = Ewma(53.0, 4.0, 500)  # mean 53 %, sigma 2
    st.sig = signature(cfg)
    await save_states(conn, cfg.key, "mem.percent", now, {(server_id, ""): st})


async def test_servers_list_has_health_and_sparklines(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await fleet(engine)
    await logged_in(engine, api, "viewer")
    rows = {s["hostname"]: s for s in (await api.get("/api/v1/servers")).json()}
    assert {h: s["health"] for h, s in rows.items()} == {
        "web-01": "healthy", "db-01": "warning", "file-01": "offline"}  # fmt: skip
    db = rows["db-01"]
    assert db["note"].startswith("mem_anomaly") and db["firing_alerts"] == 1
    m = db["metrics"]
    assert m["mem"]["value"] == 74 and m["mem"]["spark"][-1] > m["mem"]["spark"][0]
    assert m["disk"]["value"] == 40  # worst mount, not the mean
    assert m["net"]["value"] == 1500  # rx + tx
    assert 1 <= len(m["cpu"]["spark"]) <= 30
    assert rows["file-01"]["metrics"]["cpu"] == {"value": None, "spark": []}


async def test_overview_counts_fleet_pending_and_kpis(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await fleet(engine)
    await install_playbook(engine, **L3)
    await pending(engine, "app-01", settings_for())
    await logged_in(engine, api, "viewer")
    o = (await api.get("/api/v1/overview")).json()
    assert o["fleet"]["total"] == 4 and o["fleet"]["healthy"] >= 1 and o["fleet"]["offline"] == 1
    assert o["fleet"]["warning"] == 2  # db-01 (memory) + app-01 (cpu_high alert)
    assert [a["risk_level"] for a in o["pending_approvals"]] == ["L3"]
    assert o["autoremediation"] == {"env_enabled": True, "db_enabled": True, "effective": True}
    assert {i["hostname"] for i in o["active_incidents"]} == {"db-01", "app-01"}
    kpi = {k["key"]: k for k in o["kpis"]}
    assert (
        kpi["mttd_median_s"]["source"].startswith("baseline-detection")
        and kpi["mttd_median_s"]["value"] > 0
    )
    assert kpi["mttr_median_s"]["source"].startswith("baseline-full")
    assert kpi["recall_subtle_static"]["value"]["detected"] == 0  # the committed baseline: 0/20


async def test_series_carries_the_adaptive_band_from_detector_state(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await fleet(engine)
    await logged_in(engine, api, "viewer")
    r = await api.get(
        "/api/v1/servers/db-01/series", params={"metric": "mem.percent", "range": "15m"}
    )
    assert r.status_code == 200
    body = r.json()
    cfg = baseline.ewma_detector_for(get_settings(), "mem.percent")
    assert cfg is not None
    assert body["band"]["kind"] == "current_baseline" and body["band"]["ready"] is True
    p = body["points"][0]
    assert p["band"]["expected"] == pytest.approx(53.0)
    assert p["band"]["sigma"] == pytest.approx(max(2.0, cfg.min_sigma))
    assert p["band"]["hi"] == pytest.approx(
        53.0 + cfg.k * 2.0
    )  # mean + k sigma, k from adaptive.yml
    assert p["band"]["lo"] == pytest.approx(53.0 - cfg.k * 2.0)
    assert body["points"][-1]["value"] == pytest.approx(74.0)
    assert [a["rule_key"] for a in body["alerts"]] == ["mem_anomaly"]
    assert body["forecast"] is None  # forecast is for disks only
    # the static rule on the same series (deploy/rules/static.yml), for the gauge's warn/crit arcs
    assert body["thresholds"] == [
        {"rule_key": "mem_high", "op": ">", "threshold": 90.0, "severity": "warning"}
    ]


async def test_series_thresholds_follow_the_static_rules_file(
    engine: AsyncEngine, api: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet(engine)
    await logged_in(engine, api, "viewer")
    disk = (
        await api.get(
            "/api/v1/servers/db-01/series", params={"metric": "disk.used_percent", "label": "/"}
        )
    ).json()["thresholds"]
    assert [(t["rule_key"], t["threshold"], t["severity"]) for t in disk] == [
        ("disk_warn", 85.0, "warning"),
        ("disk_crit", 95.0, "critical"),
    ]
    net = await api.get("/api/v1/servers/db-01/series", params={"metric": "net.rx_bps"})
    assert net.json()["thresholds"] == []  # no static rule watches the network
    # a missing rules file shows no thresholds instead of failing the read API
    monkeypatch.setattr(get_settings(), "rules_file", tmp_path / "missing.yml")
    r = await api.get("/api/v1/servers/db-01/series", params={"metric": "mem.percent"})
    assert r.status_code == 200 and r.json()["thresholds"] == []


RULE = """
  - key: {key}
    metric: disk.used_percent
    label_glob: "{glob}"
    op: ">"
    threshold: {th}
    for_seconds: 30
    clear_for_seconds: 60
    severity: warning
    message_uz: "x {{value}}"
"""


async def test_series_thresholds_glob_and_file_changes(
    engine: AsyncEngine, api: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract on a file the test owns (not the live static.yml): the analyzer's fnmatchcase glob,
    a changed file is re-read (mtime cache), a broken file shows no thresholds."""
    await fleet(engine)
    await logged_in(engine, api, "viewer")
    rules = tmp_path / "rules.yml"
    rule = "rules:" + RULE.format(key="data_only", glob="/data*", th=70)
    rules.write_text(rule, encoding="utf-8")
    monkeypatch.setattr(get_settings(), "rules_file", rules)

    async def keys(label: str) -> list[tuple[str, float]]:
        r = await api.get(
            "/api/v1/servers/db-01/series", params={"metric": "disk.used_percent", "label": label}
        )
        assert r.status_code == 200
        return [(t["rule_key"], t["threshold"]) for t in r.json()["thresholds"]]

    assert await keys("/data") == [("data_only", 70.0)]
    assert await keys("/data2") == [("data_only", 70.0)]
    assert await keys("/") == []  # glob does not match
    assert await keys("/DATA") == []  # case-sensitive, like the analyzer
    rules.write_text(rule.replace("threshold: 70", "threshold: 75"), encoding="utf-8")
    os.utime(rules, ns=(rules.stat().st_atime_ns, rules.stat().st_mtime_ns + 1_000_000_000))
    assert await keys("/data") == [("data_only", 75.0)]  # new file version is picked up
    rules.write_text("rules: [not a rule", encoding="utf-8")
    os.utime(rules, ns=(rules.stat().st_atime_ns, rules.stat().st_mtime_ns + 2_000_000_000))
    assert await keys("/data") == []  # invalid file: no thresholds, the read API still answers


async def test_series_without_baseline_has_no_band(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await fleet(engine)
    await logged_in(engine, api, "viewer")
    body = (await api.get("/api/v1/servers/web-01/series", params={"metric": "cpu.percent"})).json()
    assert body["band"] is None and all(p["band"] is None for p in body["points"])


async def test_series_validates_range_and_server(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await fleet(engine)
    await logged_in(engine, api, "viewer")
    assert (await api.get("/api/v1/servers/nope/series", params={"metric": "x"})).status_code == 404
    bad = await api.get("/api/v1/servers/db-01/series", params={"metric": "x", "range": "9y"})
    assert bad.status_code == 422


async def test_disk_forecast_eta_for_a_rising_disk_and_none_for_a_flat_one(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    now = utcnow()
    async with engine.begin() as conn:
        rising = await add_server(conn, "file-01", "file")
        flat = await add_server(conn, "web-01", "web")
        # 40 samples / 10 min, +1 point per minute (60 %/h), ending at 60 %
        await add_samples(
            conn, rising, "disk.used_percent", [50 + i / 4 for i in range(41)], end=now, label="/"
        )
        await add_samples(conn, flat, "disk.used_percent", [50.0] * 41, end=now, label="/")
    await logged_in(engine, api, "viewer")
    fc = (
        await api.get(
            "/api/v1/servers/file-01/series",
            params={"metric": "disk.used_percent", "label": "/", "range": "1h"},
        )
    ).json()["forecast"]
    assert fc["qualifies"] is True and fc["method"] == "theil_sen" and fc["n"] >= 20
    assert fc["level"] == pytest.approx(60.0, abs=0.5)
    assert fc["slope_pph"] == pytest.approx(60.0, rel=0.05)
    limit = fc["limit_percent"]
    assert fc["eta_seconds"] == pytest.approx((limit - 60.0) / 60.0 * 3600, rel=0.1)
    nf = (
        await api.get(
            "/api/v1/servers/web-01/series", params={"metric": "disk.used_percent", "label": "/"}
        )
    ).json()["forecast"]
    assert nf["qualifies"] is False and nf["eta_seconds"] is None and nf["eta_at"] is None


async def test_server_detail_and_404(engine: AsyncEngine, api: httpx.AsyncClient) -> None:
    f = await fleet(engine)
    await logged_in(engine, api, "viewer")
    d = (await api.get("/api/v1/servers/db-01")).json()
    assert d["server"]["health"] == "warning" and d["open_incident"]["id"] == str(f["incident"])
    assert {x["metric"] for x in d["latest"]} >= {"mem.percent", "cpu.percent", "disk.used_percent"}
    assert (await api.get("/api/v1/servers/ghost")).status_code == 404


async def test_incident_detail_has_alerts_actions_timeline_and_signal(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    f = await fleet(engine)
    await install_playbook(engine, **L3)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
                "details) VALUES ('system', 'analyzer', 'incident.opened', 'incident', :i, '{}')"
            ),
            {"i": str(f["incident"])},
        )
    await logged_in(engine, api, "viewer")
    d = (await api.get(f"/api/v1/incidents/{f['incident']}")).json()
    assert d["incident"]["hostname"] == "db-01" and [a["rule_key"] for a in d["alerts"]] == [
        "mem_anomaly"
    ]
    assert [t["action"] for t in d["timeline"]] == ["incident.opened"]
    s = d["signal"]
    assert (s["metric"], s["observed"], s["threshold"]) == ("mem.percent", 74, 61)
    assert s["expected"] == pytest.approx(53.0) and s["current"] == pytest.approx(74.0)
    assert s["deviation_sigma"] == pytest.approx(10.5)  # (74 - 53) / 2
    assert d["protections"]["autoremediation"]["effective"] is True
    assert (
        await api.get("/api/v1/incidents/00000000-0000-0000-0000-000000000000")
    ).status_code == 404
    assert (await api.get("/api/v1/incidents/not-a-uuid")).status_code == 422
    lst = (await api.get("/api/v1/incidents", params={"status": "open"})).json()
    assert [i["hostname"] for i in lst] == ["db-01"] and lst[0]["alert_count"] == 1
    assert (await api.get("/api/v1/incidents", params={"status": "bogus"})).status_code == 422


async def test_actions_and_playbooks_lists(engine: AsyncEngine, api: httpx.AsyncClient) -> None:
    await install_playbook(engine, **L3)
    aid = await pending(engine, "web-01", settings_for())
    await logged_in(engine, api, "viewer")
    lst = (await api.get("/api/v1/actions", params={"status": "pending_approval"})).json()
    assert [a["id"] for a in lst] == [str(aid)] and lst[0]["risk_level"] == "L3"
    assert lst[0]["playbook_key"] == "kill_cpu_hog" and lst[0]["approval_expires_at"]
    assert (await api.get("/api/v1/actions", params={"hostname": "nope"})).json() == []
    one = (await api.get(f"/api/v1/actions/{aid}")).json()
    assert one["plan"][0]["output"]["target"]["pid"] == 4321  # what the approver is shown
    assert "yes (pid 4321" in one["approval_text"]
    pbs = (await api.get("/api/v1/playbooks")).json()
    assert (
        pbs[0]["key"] == "kill_cpu_hog" and pbs[0]["risk_level"] == "L3" and pbs[0]["runs_24h"] == 1
    )


async def test_protections_report_breaker_and_cooldown(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await install_playbook(engine, **L3)
    await pending(engine, "web-01", settings_for())
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE servers SET auto_remediation_paused = true, "
                                "auto_remediation_paused_reason = 'failed 3x'"))  # fmt: skip
    await logged_in(engine, api, "viewer")
    p = (await api.get("/api/v1/protections")).json()
    srv = p["servers"][0]
    assert srv["paused"] is True and srv["reason"] == "failed 3x"
    assert srv["cooldown_remaining_s"] > 0  # the action just ran: the playbook cooldown is open
    assert "process.kill_top" in p["backend_command_types"]


# ----------------------------------------------------------------------------- experiments


def write_results(root: Path, name: str, rows: list[dict[str, str]]) -> None:
    d = root / name
    d.mkdir(parents=True)
    cols = ["row_type", "mode", "negative", "subtle", "detected", "mttd_s", "mttr_s"]
    with (d / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows({"row_type": "injection", "mode": "full", **r} for r in rows)
    (d / "summary.md").write_text("# summary\n")


def test_experiment_metrics_are_computed_from_the_csv(tmp_path: Path) -> None:
    write_results(tmp_path, "baseline-full-x", [
        {"negative": "0", "subtle": "0", "detected": "1", "mttd_s": "40", "mttr_s": "100"},
        {"negative": "0", "subtle": "0", "detected": "1", "mttd_s": "60", "mttr_s": "120"},
        {"negative": "0", "subtle": "1", "detected": "0", "mttd_s": "", "mttr_s": ""},
        {"negative": "1", "subtle": "0", "detected": "0", "mttd_s": "", "mttr_s": ""},
    ])  # fmt: skip
    exps = list_experiments(settings_for().model_copy(update={"experiments_results_dir": tmp_path}))
    m = exps[0]["metrics"]
    assert m["obvious"] == {"n": 2, "detected": 2} and m["subtle"] == {"n": 1, "detected": 0}
    assert m["mttd_median_s"] == 50 and m["mttr_median_s"] == 110 and m["injections"] == 4


async def test_experiment_summary_is_served_but_never_outside_the_results_dir(
    engine: AsyncEngine, api: httpx.AsyncClient
) -> None:
    await logged_in(engine, api, "viewer")
    names = [e["name"] for e in (await api.get("/api/v1/experiments")).json() if e["has_summary"]]
    assert any(n.startswith("baseline-detection") for n in names)
    ok = await api.get(f"/api/v1/experiments/{names[0]}")
    assert ok.status_code == 200 and ok.headers["content-type"].startswith("text/plain")
    for evil in ("..", "../..", "%2e%2e%2f%2e%2e%2fCLAUDE.md", "nope"):
        assert (await api.get(f"/api/v1/experiments/{evil}")).status_code == 404, evil


def test_band_projection_uses_a_seasonal_bucket_when_it_is_trained() -> None:
    from datetime import UTC, datetime

    from app.analyzer.adaptive.config import EwmaDetector, Seasonality

    cfg = EwmaDetector(
        key="x", kind="ewma", metric="cpu.percent", k=3, alpha=0.1, min_sigma=1, warmup_samples=1,
        for_seconds=60, clear_for_seconds=60, severity="warning", message_uz="{value}",
        seasonality=Seasonality(period_seconds=3600, buckets=4, min_bucket_samples=3),
    )  # fmt: skip
    st = SeriesState()
    st.main = Ewma(50.0, 25.0, 100)
    ts = datetime(2026, 1, 1, 0, 20, tzinfo=UTC)  # 1200 s into the cycle -> bucket 1
    st.buckets[1] = Ewma(80.0, 1.0, 10)
    b = baseline.Baseline(cfg.key, cfg, st)
    assert b.expected_at(ts) == (80.0, 5.0)  # bucket mean; sigma from main (no residuals yet)
    other = datetime(2026, 1, 1, 0, 50, tzinfo=UTC)  # bucket 3: untrained -> global mean
    assert b.expected_at(other)[0] == 50.0
