"""ML detectors through the REAL analyzer cycle (test Postgres): alerts, incidents, resolve,
replay == live, safety (diagnostics-only), lazy imports and the clean-data training guards."""

import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.analyzer.engine import CycleResult, NewAlert, run_cycle
from app.analyzer.ml import model as mdl
from app.analyzer.ml.config import AnomalyConfig, ForecastConfig, MlConfig, MlConfigError
from app.analyzer.ml.features import (
    FEATURE_NAMES,
    FEATURE_SPEC_VERSION,
    build_frame,
    window_features,
)
from app.analyzer.ml.forecast_runner import run_forecast
from app.analyzer.ml.loader import load_detectors
from app.analyzer.ml.model import LoadedModel
from app.analyzer.ml.replay import replay_ml
from app.analyzer.ml.runner import MlRuntime
from app.analyzer.ml.train import clean_windows
from app.core.config import Settings
from tests.helpers import make_server

STEP = 15
FAST = mdl.TrainParams(n_estimators=60, max_samples=128)
SETTINGS = Settings(telegram_bot_token=None, telegram_chat_id="123")  # type: ignore[call-arg]


RNG = np.random.default_rng(5)  # one stream: consecutive samples must differ (std > 0)


def node_rows(cpu: float, mem: float, io: float = 5):  # type: ignore[no-untyped-def]
    def noisy(centre: float) -> float:
        return float(np.expm1(centre + RNG.normal(0, 0.1)))

    return [
        ("cpu.percent", "", cpu + RNG.normal(0, 1)),
        ("mem.percent", "", mem + RNG.normal(0, 1)),
        ("disk.read_bps", "", noisy(io)),
        ("disk.write_bps", "", noisy(io)),
        ("net.rx_bps", "eth0", noisy(io)),
        ("net.tx_bps", "eth0", noisy(io)),
    ]


def fcfg() -> ForecastConfig:
    return ForecastConfig(
        window_seconds=600, min_points=20, limit_percent=95, horizon_seconds=3600,
        for_seconds=60, clear_for_seconds=60, message_uz="{server} {label} {eta_min:.0f} min",
    )  # fmt: skip


def acfg() -> AnomalyConfig:
    return AnomalyConfig(message_uz="{server} {value:.2f}>{threshold:.2f} {top}")


async def put(engine: AsyncEngine, sid, ts, rows) -> None:  # type: ignore[no-untyped-def]
    async with engine.begin() as conn:
        for metric, label, v in rows:
            await conn.execute(
                text("INSERT INTO metric_samples (server_id, ts, metric, label, value) "
                     "VALUES (:s, :ts, :m, :l, :v)"),
                {"s": sid, "ts": ts, "m": metric, "l": label, "v": v},
            )  # fmt: skip


async def alerts(engine: AsyncEngine, detector: str):  # type: ignore[no-untyped-def]
    async with engine.connect() as conn:
        return (await conn.execute(
            text("SELECT rule_key, label, message, started_at, resolved_at, state, incident_id "
                 "FROM alerts WHERE detector = :d ORDER BY started_at"), {"d": detector},
        )).all()  # fmt: skip


async def test_forecast_alert_fires_on_a_ramp_resolves_when_flat_and_equals_replay(
    engine: AsyncEngine,
) -> None:
    cfg = fcfg()
    end = datetime.now(UTC).replace(microsecond=0)
    n = 90
    t0 = end - timedelta(seconds=STEP * (n - 1))
    async with engine.begin() as conn:
        sid = await make_server(conn, "file-01")
    series: list[tuple[datetime, float]] = []
    for i in range(n):
        ts = t0 + timedelta(seconds=STEP * i)
        v = (
            30.0 + 0.1 * STEP * min(i, 50)
            if i < 70
            else 30.0 + 0.1 * STEP * 50 * 0 + 75.0 - 0.5 * (i - 70)
        )
        series.append((ts, v))
        await put(engine, sid, ts, [("disk.used_percent", "/data", v),
                                    ("disk.used_percent", "/", 14.0)])  # fmt: skip
        await run_cycle(engine, [], SETTINGS, now=ts, forecast=cfg)
    rows = await alerts(engine, "forecast")
    assert len(rows) == 1 and rows[0].label == "/data"  # '/' is flat: never alerts
    assert "file-01 /data" in rows[0].message and rows[0].incident_id is not None
    assert rows[0].resolved_at is not None  # the disk went down again => resolved
    data = {
        ("file-01", "disk.used_percent", "/data"): series,
        ("file-01", "disk.used_percent", "/"): [(t, 14.0) for t, _ in series],
    }
    got = replay_ml(MlConfig(forecast=cfg), None, data, max_gap=40, tolerance=2)
    assert [(a.label, a.started_at, a.resolved_at) for a in got] == [
        (r.label, r.started_at, r.resolved_at) for r in rows
    ]


async def test_failed_forecast_savepoint_does_not_publish_rolled_back_alerts(
    engine: AsyncEngine,
) -> None:
    end = datetime.now(UTC)
    async with engine.begin() as conn:
        server_id = await make_server(conn, "web-01")
    for i in range(40):
        await put(
            engine,
            server_id,
            end - timedelta(seconds=STEP * (39 - i)),
            [("disk.used_percent", "/first", 30.0 + i), ("disk.used_percent", "/reject", 30.0 + i)],
        )
    result = CycleResult(fired=1)
    new_alerts: list[NewAlert] = []
    async with engine.begin() as conn:
        await conn.execute(
            text("""
            CREATE FUNCTION pg_temp.reject_forecast() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.label = '/reject' THEN RAISE EXCEPTION 'forecast test rollback'; END IF;
                RETURN NEW;
            END $$;
        """)
        )
        await conn.execute(
            text("""
            CREATE TRIGGER reject_forecast BEFORE INSERT ON alerts
            FOR EACH ROW EXECUTE FUNCTION pg_temp.reject_forecast();
        """)
        )
        try:
            await run_forecast(conn, fcfg(), SETTINGS, end, new_alerts, result)
            assert not new_alerts
            assert result.fired == 1 and result.resolved == 0
            assert (await conn.execute(text("SELECT count(*) FROM alerts"))).scalar_one() == 0
        finally:
            await conn.execute(text("DROP TRIGGER reject_forecast ON alerts"))
            await conn.execute(text("DROP FUNCTION pg_temp.reject_forecast()"))


def synthetic_model(host: str) -> LoadedModel:
    """Isolation Forest on the real feature layout, trained on a synthetic 'normal' node:
    cpu ~20 %, mem ~30 %, small I/O and network."""
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    per: dict[tuple[str, str], list[tuple[datetime, float]]] = {}
    for i in range(700):
        for metric, label, v in node_rows(20, 30):
            per.setdefault((metric, label), []).append((t0 + timedelta(seconds=STEP * i), v))
    frame = build_frame(per)
    assert frame is not None
    _, x = window_features(frame, 120, 6, 40)
    x = x[:600]
    nm, thr, qs, exc = mdl.fit_node(x, FAST, val_start=480)
    now = datetime.now(UTC)
    info = mdl.NodeInfo(file=f"{host}.joblib", sha256="", n_train=480, n_val=120, threshold=thr,
                        score_quantiles=qs, val_exceed_rate=exc, train_from=now, val_from=now,
                        train_to=now)  # fmt: skip
    import numpy
    import sklearn

    man = mdl.Manifest(version="20260101T000000Z-abcdef01", created_at=now,
                       feature_spec=FEATURE_SPEC_VERSION, feature_names=list(FEATURE_NAMES),
                       window_seconds=120, min_rows=6, max_gap=40, params=FAST,
                       sklearn_version=sklearn.__version__, numpy_version=numpy.__version__,
                       sources=[], nodes={host: info})  # fmt: skip
    return LoadedModel(man, {host: nm})


async def test_anomaly_alert_has_explanation_no_false_alarm_and_equals_replay(
    engine: AsyncEngine,
) -> None:
    model = synthetic_model("web-01")
    cfg = acfg()
    rt = MlRuntime(MlConfig(anomaly=cfg), model)
    end = datetime.now(UTC).replace(microsecond=0)
    n = 80
    t0 = end - timedelta(seconds=STEP * (n - 1))
    async with engine.begin() as conn:
        sid = await make_server(conn, "web-01")
    data: dict[tuple[str, str, str], list[tuple[datetime, float]]] = {}
    for i in range(n):
        ts = t0 + timedelta(seconds=STEP * i)
        # fault: CPU, RAM, I/O and network all shift together (a 2-signal shift alone is
        # diluted among the 18 features: ADR 0009 limitations)
        rows = node_rows(75, 80, 9) if 40 <= i < 60 else node_rows(20, 30)
        await put(engine, sid, ts, rows)
        for metric, label, v in rows:
            data.setdefault(("web-01", metric, label), []).append((ts, v))
        await run_cycle(engine, [], SETTINGS, now=ts, ml=rt)
    rows = await alerts(engine, "ml")
    assert len(rows) == 1 and rows[0].rule_key == "ml_anomaly"
    assert rows[0].started_at >= t0 + timedelta(seconds=STEP * 40)  # nothing before the fault
    assert "(norm." in rows[0].message  # the explanation (top contributing features) is attached
    assert rows[0].resolved_at is not None and rows[0].incident_id is not None
    got = replay_ml(MlConfig(anomaly=cfg), model, data, max_gap=40, tolerance=2)
    assert [(a.started_at, a.resolved_at) for a in got] == [
        (r.started_at, r.resolved_at) for r in rows
    ]


async def test_unknown_node_and_missing_model_are_silent(engine: AsyncEngine) -> None:
    rt = MlRuntime(MlConfig(anomaly=acfg()), synthetic_model("other-01"))
    now = datetime.now(UTC).replace(microsecond=0)
    async with engine.begin() as conn:
        sid = await make_server(conn, "web-01")
    for i in range(12):
        ts = now - timedelta(seconds=STEP * (11 - i))
        await put(engine, sid, ts, node_rows(95, 95))
        await run_cycle(engine, [], SETTINGS, now=ts, ml=rt)
    assert await alerts(engine, "ml") == []
    await run_cycle(engine, [], SETTINGS, now=now, ml=MlRuntime(MlConfig(anomaly=acfg()), None))


def test_ml_alerts_may_only_trigger_read_only_playbooks() -> None:
    from app.responder.playbooks import STATISTICAL_DETECTORS, load_playbooks

    assert {"ml", "forecast"} <= STATISTICAL_DETECTORS
    pbs = load_playbooks(Path(__file__).resolve().parents[3] / "deploy" / "playbooks")
    safe = {p.playbook.key for p in pbs if p.playbook.statistically_safe}
    assert safe == {"collect_diagnostics"}  # kill/cleanup/restart never run on an ML alert


def test_statistical_imports_follow_enabled_detectors() -> None:
    code = """
import sys
from pathlib import Path
import app.analyzer.__main__
from app.analyzer.ml.loader import load_detectors
from app.core.config import Settings

settings = Settings(ml_enabled=False, forecast_enabled=False, ml_file=Path("unused"))
assert load_detectors(settings, frozenset()) == (None, None)
assert not {"numpy", "sklearn"} & set(sys.modules)
settings = settings.model_copy(
    update={"forecast_enabled": True, "ml_file": Path("../deploy/rules/ml.yml")}
)
ml, forecast = load_detectors(settings, frozenset())
assert ml is None and forecast is not None
from app.analyzer.ml.forecast_runner import run_forecast
assert run_forecast and "numpy" in sys.modules and "sklearn" not in sys.modules
import app.services.baseline
assert "sklearn" not in sys.modules
"""
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
    )
    assert r.returncode == 0, r.stderr


def test_invalid_disabled_anomaly_config_does_not_block_forecast(tmp_path: Path) -> None:
    path = tmp_path / "ml.yml"
    path.write_text("ml:\n  anomaly: invalid\n  forecast:\n    message_uz: '{label}'\n")
    settings = SETTINGS.model_copy(
        update={
            "ml_file": path,
            "ml_enabled": False,
            "forecast_enabled": True,
        }
    )
    ml, forecast = load_detectors(settings, frozenset())
    assert ml is None and forecast is not None
    with pytest.raises(MlConfigError, match="anomaly"):
        load_detectors(settings.model_copy(update={"ml_enabled": True}), frozenset())


# ----------------------------------------------------------------- training guards


async def make_run(
    engine: AsyncEngine, name: str, start: datetime, inj: list[tuple[str, str, int, int]]
):  # type: ignore[no-untyped-def]
    rid = uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO experiment_runs "
                "(id, name, mode, plan_sha256, status, config, started_at, finished_at) "
                "VALUES (:i, :n, 'detection', 'x', 'completed', '{}'::jsonb, :s, :f)"
            ),
            {"i": rid, "n": name, "s": start, "f": start + timedelta(hours=3)},
        )  # fmt: skip
        for seq, (key, kind, a, b) in enumerate(inj):
            await conn.execute(
                text(
                    "INSERT INTO fault_injections (run_id, seq, scenario_key, repetition, node, "
                    "kind, params, subtle, duration_seconds, status, injected_at, cleared_at) "
                    "VALUES (:r, :q, :k, 1, 'web-01', :kd, '{}'::jsonb, false, :d, 'done', :a, :b)"
                ),
                {"r": rid, "q": seq, "k": key, "kd": kind, "d": b - a,
                 "a": start + timedelta(seconds=a), "b": start + timedelta(seconds=b)},
            )  # fmt: skip
    return rid


async def test_training_accepts_only_clean_windows_of_soak_and_tuning(engine: AsyncEngine) -> None:
    start = datetime(2026, 3, 1, tzinfo=UTC)
    soak = await make_run(engine, "soak", start, [("s1", "none", 0, 3600)])
    wins = await clean_windows(engine, [soak])
    assert len(wins) == 1 and wins[0].plan == "soak"
    base = await make_run(engine, "baseline", start + timedelta(days=1), [("b1", "none", 0, 3600)])
    with pytest.raises(mdl.ModelError, match="only"):
        await clean_windows(engine, [base])  # a test-set plan can never train
    await make_run(engine, "holdout", start + timedelta(minutes=30), [("h1", "cpu", 600, 900)])
    with pytest.raises(mdl.ModelError, match="test-set"):
        await clean_windows(engine, [soak])  # soak span overlaps a holdout run


async def test_fault_edges_are_clipped_and_a_fault_inside_a_window_is_refused(
    engine: AsyncEngine,
) -> None:
    start = datetime(2026, 4, 1, tzinfo=UTC)
    soak = await make_run(engine, "soak", start, [("s1", "none", 0, 7200)])
    # a fault of ANOTHER run (any plan) ending 100 s into the window: +300 s margin is cut off
    other = await make_run(engine, "smoke", start - timedelta(hours=3, seconds=-100), [])
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO fault_injections (run_id, seq, scenario_key, repetition, node, kind, "
                 "params, subtle, duration_seconds, status, injected_at, cleared_at) VALUES "
                 "(:r, 0, 'f', 1, 'web-01', 'cpu', '{}'::jsonb, false, 100, 'done', :a, :b)"),
            {"r": other, "a": start - timedelta(seconds=200), "b": start + timedelta(seconds=100)},
        )  # fmt: skip
    (w,) = await clean_windows(engine, [soak])
    assert (w.lo - start).total_seconds() >= 400  # 100 s + 300 s margin
    start2 = datetime(2026, 5, 1, tzinfo=UTC)
    bad = await make_run(engine, "soak", start2, [("s1", "none", 0, 7200)])
    o2 = await make_run(engine, "smoke", start2 - timedelta(hours=3, seconds=-3000), [])
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO fault_injections (run_id, seq, scenario_key, repetition, node, kind, "
                 "params, subtle, duration_seconds, status, injected_at, cleared_at) VALUES "
                 "(:r, 0, 'f', 1, 'web-01', 'cpu', '{}'::jsonb, false, 100, 'done', :a, :b)"),
            {"r": o2, "a": start2 + timedelta(seconds=3000), "b": start2 + timedelta(seconds=3100)},
        )  # fmt: skip
    with pytest.raises(mdl.ModelError, match="INSIDE"):
        await clean_windows(engine, [bad])


async def test_firing_anomaly_alert_is_resolved_when_the_model_goes_away(
    engine: AsyncEngine,
) -> None:
    rt = MlRuntime(MlConfig(anomaly=acfg()), synthetic_model("web-01"))
    end = datetime.now(UTC).replace(microsecond=0)
    async with engine.begin() as conn:
        sid = await make_server(conn, "web-01")
    for i in range(30):
        ts = end - timedelta(seconds=STEP * (29 - i))
        await put(engine, sid, ts, node_rows(75, 80, 9))
        await run_cycle(engine, [], SETTINGS, now=ts, ml=rt)
    assert [r.state for r in await alerts(engine, "ml")] == ["firing"]
    await run_cycle(engine, [], SETTINGS, now=end, ml=MlRuntime(MlConfig(anomaly=acfg()), None))
    assert [r.state for r in await alerts(engine, "ml")] == ["resolved"]


def test_cli_rejects_out_of_range_parameters() -> None:
    from app.experiments import faultcode

    assert faultcode.main(["cpu-mem", "10", "mem_percent=99999"]) == 64
    assert faultcode.main(["disk-io", "10", "file_mb=nan"]) == 64
    assert faultcode.main(["disk-io", "10", "file_mb=abc"]) == 64


def test_manifest_with_a_path_in_the_model_file_is_refused(tmp_path: Path) -> None:
    from tests.ml.test_model_detect import fit, info, manifest

    nm, thr = fit()
    v = "20260101T000000Z-deadbeef"
    bad = info(thr)
    bad.file = "../../etc/x.joblib"
    man = manifest(v, {"web-01": info(thr)})
    mdl.save_model(tmp_path, man, {"web-01": nm})
    p = tmp_path / v / mdl.MANIFEST_FILE
    import json

    d = json.loads(p.read_text())
    d["nodes"]["web-01"]["file"] = bad.file
    p.write_text(json.dumps(d))
    with pytest.raises(mdl.ModelError, match="unsafe"):
        mdl.load_model(tmp_path)
