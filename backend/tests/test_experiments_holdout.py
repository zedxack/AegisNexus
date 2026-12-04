"""Arm filtering, recall rows and FP/hour of the Stage 9 holdout report (hand-made run data; the
statistics themselves are tested in test_experiments_stats*.py)."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from app.analyzer.ml import model as mdl
from app.analyzer.ml.config import AnomalyConfig, ForecastConfig
from app.analyzer.ml.features import (
    FEATURE_NAMES,
    FEATURE_SPEC_VERSION,
    SIGNALS,
    build_frame,
    window_features,
)
from app.analyzer.ml.model import LoadedModel
from app.experiments import holdout
from app.experiments import matching as m
from app.experiments.compare import match_arm
from app.experiments.report import RunData

T0 = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)


def _inj(
    key: str, kind: str, node: str, start_min: int, dur_s: int = 300, rep: int = 1
) -> m.Injection:
    at = T0 + timedelta(minutes=start_min)
    return m.Injection(
        uuid.uuid4(), key, rep, node, kind, True, at, at + timedelta(seconds=dur_s), dur_s
    )


def _alert(det: str, node: str, at: datetime, rule: str = "r") -> m.AlertRec:
    return m.AlertRec(uuid.uuid4(), node, rule, "", det, at, None)


def _run() -> RunData:
    injs = [
        _inj("web_cpu_mem", "cpu-mem", "web-01", 5),
        _inj("net", "net-burst", "web-01", 30),
        _inj("neg_normal", "none", "web-01", 60, 900),
    ]
    alerts = [
        _alert("adaptive", "web-01", T0 + timedelta(minutes=6)),  # detects web_cpu_mem (B, C)
        _alert("ml", "web-01", T0 + timedelta(minutes=31)),  # detects net (C only)
        _alert("static", "web-01", T0 + timedelta(minutes=65)),  # inside the negative: FP of A/B/C
        _alert("forecast", "web-01", T0 + timedelta(minutes=6)),  # never part of an arm
    ]
    return RunData(
        uuid.uuid4(), "holdout", "detection", "completed", {}, T0, T0 + timedelta(hours=2),
        injs, [], alerts, [], timedelta(seconds=60),
    )  # fmt: skip


def test_arms_are_detector_filters_of_the_same_alerts_and_exclude_forecast() -> None:
    d = _run()
    assert {a.detector for a in holdout.arm_alerts(d, holdout.ARMS["A"])} == {"static"}
    assert {a.detector for a in holdout.arm_alerts(d, holdout.ARMS["B"])} == {"static", "adaptive"}
    assert {a.detector for a in holdout.arm_alerts(d, holdout.ARMS["C"])} == {
        "static",
        "adaptive",
        "ml",
    }


def test_recall_rows_per_arm_and_pooled() -> None:
    d = _run()
    outs = {n: match_arm(d, holdout.arm_alerts(d, s)) for n, s in holdout.ARMS.items()}
    rows = {r["scenario"]: r for r in holdout.recall_rows(d, outs)}
    assert [rows["web_cpu_mem"][a]["k"] for a in "ABC"] == [0, 1, 1]
    assert [rows["net"][a]["k"] for a in "ABC"] == [0, 0, 1]
    assert [rows["ALL"][a]["k"] for a in "ABC"] == [0, 1, 2] and rows["ALL"]["C"]["n"] == 2
    assert rows["web_cpu_mem"]["B"]["mttd_median"] == 60.0
    assert "neg_normal" not in rows  # negatives are not fault scenarios


def test_fp_per_hour_comes_from_negative_windows_with_exact_ci() -> None:
    d = _run()
    outs = {n: match_arm(d, holdout.arm_alerts(d, s)) for n, s in holdout.ARMS.items()}
    summary, detail = holdout.fp_rows(d, outs)
    pooled = summary["A"]["negatives"]["pooled"]
    assert pooled["fp_raw"] == 1 and abs(pooled["hours"] - 0.25) < 1e-9
    rate, lo, hi = pooled["rate_raw"]
    assert abs(rate - 4.0) < 1e-9 and 0 < lo < rate < hi  # exact Poisson CI is asymmetric
    assert [x["arms"] for x in detail] == [["A", "B", "C"]]
    assert "neg_normal" in detail[0]["context"]


# ------------------------------------------------------------------ forecast_core (thesis numbers)

DISK = "disk.used_percent"
FILL_S = 1500  # ramp length of the synthetic fast fill


def _ramp(
    node: str, start: datetime, top: float = 95.0, flat_before_s: int = 900, ramp_s: int = FILL_S
) -> dict[tuple[str, str, str], list[tuple[datetime, float]]]:
    """25 % flat for 15 min, then linear to `top` over ramp_s (15 s samples): a perfect line."""
    pts = [
        (start - timedelta(seconds=flat_before_s - 15 * i), 25.0)
        for i in range(flat_before_s // 15)
    ]
    n = ramp_s // 15
    pts += [(start + timedelta(seconds=15 * i), 25.0 + (top - 25.0) * i / n) for i in range(n + 1)]
    return {(node, DISK, "/data"): pts}


def _fill_run(alerts: list[m.AlertRec], inj: m.Injection, config: dict | None = None) -> RunData:  # type: ignore[type-arg]
    return RunData(
        uuid.uuid4(), "holdout", "detection", "completed", config or {}, T0,
        T0 + timedelta(hours=2), [inj], [], alerts, [], timedelta(seconds=60),
    )  # fmt: skip


def _fcfg() -> ForecastConfig:
    # the FROZEN holdout parameters (deploy/rules/ml.yml): window 600 s, gate 0.7, horizon 3600 s
    return ForecastConfig(
        message_uz="{server}",
        limit_percent=95,
        min_used_percent=20,
        window_seconds=600,
        min_positive_fraction=0.7,
        horizon_seconds=3600,
    )


def test_forecast_lead_time_eta_error_false_forecast_and_static_lead() -> None:
    start = T0 + timedelta(minutes=20)
    inj = m.Injection(uuid.uuid4(), "fill", 1, "file-01", "disk-trend", True, start,
                      start + timedelta(seconds=FILL_S), FILL_S)  # fmt: skip
    alerts = [
        _alert("forecast", "file-01", start + timedelta(seconds=720), "disk_forecast"),
        _alert("forecast", "web-01", start + timedelta(seconds=10), "disk_forecast"),  # false
        _alert("static", "file-01", start + timedelta(seconds=1200), "disk_warn"),
        _alert("adaptive", "file-01", start + timedelta(seconds=30), "mem_drift"),  # never a lead
    ]
    res = holdout.forecast_core(_fill_run(alerts, inj), _ramp("file-01", start), _fcfg())
    (row,) = res["rows"]
    assert row["detected"] and row["alert_after_start_s"] == 720
    # the line reaches 90 % at sample 93 (first >= 89.5) and 95 % at the last sample
    assert row["lead_to_95_s"] == FILL_S - 720 and row["lead_to_90_s"] == 93 * 15 - 720
    assert abs(row["eta_error_at_alert_s"]) < 1.0 and abs(row["eta_error_75_s"]) < 1.0
    # window (600 s) still holds the flat part at 25 % of the ramp: the ETA is LATE (positive error)
    assert row["eta_error_25_s"] > 60
    assert (
        row["static_lead_to_95_s"] == FILL_S - 1200
    )  # reported next to, never mixed into, the lead
    assert res["forecast_alerts"] == 2 and len(res["false_forecasts"]) == 1
    assert res["false_forecasts"][0]["node"] == "web-01"
    s = res["summary"]["fill"]
    assert s["k"] == s["n"] == 1 and s["lead_to_95"]["median"] == FILL_S - 720


def test_forecast_missing_alert_and_ramp_that_stops_below_the_limit() -> None:
    start = T0 + timedelta(minutes=20)
    inj = m.Injection(uuid.uuid4(), "fill", 1, "file-01", "disk-trend", True, start,
                      start + timedelta(seconds=FILL_S), FILL_S)  # fmt: skip
    cfg = {"plan_text": "scenarios:\n  - {key: fill, params: {target_percent: 95}}\n"}
    res = holdout.forecast_core(_fill_run([], inj, cfg), _ramp("file-01", start, top=92.0), _fcfg())
    (row,) = res["rows"]
    assert not row["detected"] and row["lead_to_95_s"] is None and row["alert_at"] is None
    assert (
        row["t95"] is None and row["t90"] is not None
    )  # never reached 94.5 %: n shrinks, truth extrapolated
    assert row["extrapolated"] is True
    assert res["summary"]["fill"]["lead_to_95"] is None and res["false_forecasts"] == []


# ------------------------------------------------------------------ posthoc_core (thesis numbers)


def _trained_web01() -> tuple[
    LoadedModel, dict[tuple[str, str, str], list[tuple[datetime, float]]], int
]:
    """A tiny real Isolation Forest on 2 h of clean synthetic samples (no mocks); returns the
    model, a 2 h + 30 min series (the last 30 min cpu/mem = fault) and the fault start index."""
    rng = np.random.default_rng(5)
    n_clean, n_fault = 480, 120
    ts = [T0 + timedelta(seconds=15 * i) for i in range(n_clean + n_fault)]
    cpu = 20 + rng.normal(0, 1.5, len(ts))
    mem = 40 + rng.normal(0, 1.0, len(ts))
    cpu[n_clean:], mem[n_clean:] = 92 + rng.normal(0, 1, n_fault), 88 + rng.normal(0, 1, n_fault)
    cols = {"cpu.percent": cpu, "mem.percent": mem}
    for name, _ in SIGNALS[2:]:
        cols[name] = np.full(len(ts), 1000.0) + rng.normal(0, 5, len(ts))
        # all six signals move in the fault: a 2-of-18 feature shift is diluted by the forest
        # (ADR 0009), which is a model property, not what this test is about
        cols[name][n_clean:] = 90000.0 + rng.normal(0, 500, n_fault)
    data = {("web-01", k, ""): list(zip(ts, v.tolist(), strict=True)) for k, v in cols.items()}
    frame = build_frame({(k[1], k[2]): v for k, v in data.items()})
    assert frame is not None
    idx, x = window_features(frame, 120, 6, 40)
    clean = np.array([i < n_clean for i in idx])
    params = mdl.TrainParams(n_estimators=60, max_samples=128, threshold_quantile=0.995)
    val_start = int(clean.sum() * 0.8)
    nm, thr, qs, rate = mdl.fit_node(x[clean], params, val_start=val_start)
    import numpy
    import sklearn

    info = mdl.NodeInfo(
        file="web-01.joblib", sha256="", n_train=val_start, n_val=int(clean.sum()) - val_start,
        threshold=thr, score_quantiles=qs, val_exceed_rate=rate, train_from=T0, val_from=T0, train_to=T0,
    )  # fmt: skip
    man = mdl.Manifest(
        version="20260101T000000Z-aaaaaaaa", created_at=T0, feature_spec=FEATURE_SPEC_VERSION,
        feature_names=list(FEATURE_NAMES), window_seconds=120, min_rows=6, max_gap=40, params=params,
        sklearn_version=sklearn.__version__, numpy_version=numpy.__version__, sources=[],
        nodes={"web-01": info},
    )  # fmt: skip
    return LoadedModel(man, {"web-01": nm}), data, n_clean


def test_posthoc_core_scores_fault_above_threshold_and_clean_below() -> None:
    model, data, n_clean = _trained_web01()
    t_fault = T0 + timedelta(seconds=15 * n_clean)
    quiet_at = T0 + timedelta(seconds=15 * 380)
    injs = [
        m.Injection(uuid.uuid4(), "fault", 1, "web-01", "cpu-mem", True, t_fault + timedelta(seconds=60),
                    t_fault + timedelta(seconds=900), 840),
        m.Injection(uuid.uuid4(), "neg", 1, "web-01", "none", False, quiet_at,
                    quiet_at + timedelta(seconds=600), 600),
    ]  # fmt: skip
    d = RunData(uuid.uuid4(), "holdout", "detection", "completed", {}, T0, T0 + timedelta(hours=3),
                injs, [], [], [], timedelta(seconds=60))  # fmt: skip
    cfg = AnomalyConfig(message_uz="{server} {value}", for_seconds=60, threshold_quantile=0.995)
    out = holdout.posthoc_core(d, data, cfg, model, gap=40.0, tolerance=30.0)
    rows = {r["scenario"]: r for r in out["rows"]}
    f, q = rows["fault"], rows["neg"]
    assert f["max_over_threshold"] > 1.0 and f["samples_above"] > 0
    assert f["longest_run_s"] >= cfg.for_seconds  # enough to fire ...
    assert out["replayed_alerts"] >= 1  # ... and the replay agrees
    assert f["threshold"] == out["thresholds"]["web-01"] == model.threshold("web-01", None, 0.995)
    # clean data sits inside the calibration slice: by construction ~0.5 % of windows exceed a 0.995
    # quantile, but never for long enough to alert; the fault is far above it
    assert q["samples_above"] <= 1 and q["longest_run_s"] < cfg.for_seconds
    assert q["max_over_threshold"] < f["max_over_threshold"]
    assert (
        q["negative"] is True and f["negative"] is False and out["model"] == model.manifest.version
    )


# ------------------------------------------------------------------ attribution, pairing, gates


def test_on_topic_rules_by_fault_kind_and_off_topic_mem_drift_on_a_disk_fill() -> None:
    assert holdout.on_topic("disk-trend", "disk_forecast") and holdout.on_topic(
        "disk-trend", "disk_warn"
    )
    assert not holdout.on_topic("disk-trend", "mem_drift")  # the tmpfs side effect
    assert not holdout.on_topic("disk-io", "mem_drift")
    assert holdout.on_topic("cpu-mem", "mem_anomaly") and holdout.on_topic("cpu-mem", "cpu_high")
    assert holdout.on_topic("net-burst", "ml_anomaly")  # multivariate detector: on topic everywhere
    assert not holdout.on_topic("net-burst", "disk_warn") and not holdout.on_topic("unknown", "x")


def _fill_inj(rep: int = 1, node: str = "db-01") -> m.Injection:
    start = T0 + timedelta(minutes=30 * rep)
    return m.Injection(uuid.uuid4(), "fill", rep, node, "disk-trend", True, start,
                       start + timedelta(minutes=20), 1200)  # fmt: skip


def test_rule_1_counts_an_off_topic_alert_but_on_topic_recall_and_first_alerts_do_not() -> None:
    inj = _fill_inj()
    alerts = [
        _alert("adaptive", "db-01", inj.injected_at + timedelta(seconds=50), "mem_drift"),
        _alert("forecast", "db-01", inj.injected_at + timedelta(seconds=570), "disk_forecast"),
    ]
    d = _fill_run(alerts, inj)
    outs = {n: match_arm(d, holdout.arm_alerts(d, s)) for n, s in holdout.ARMS.items()}
    solo = {"forecast": match_arm(d, holdout.arm_alerts(d, holdout.SOLO["forecast"]))}
    row = {
        r["scenario"]: r
        for r in holdout.recall_rows(d, {**outs, "solo:forecast": solo["forecast"]})
    }["fill"]
    assert row["B"]["k"] == 1 and row["B"]["k_on"] == 0  # rule 1: detected; on-topic: not
    assert (
        row["A"]["k"] == 0 and row["solo:forecast"]["k"] == 1 and row["solo:forecast"]["k_on"] == 1
    )
    (fa,) = holdout.first_alerts(d)
    assert fa["first_any"] == "adaptive/mem_drift" and fa["first_any_s"] == 50
    assert fa["first_on_topic"] == "forecast/disk_forecast" and fa["first_on_topic_s"] == 570
    assert fa["kind"] == "disk-trend" and "forecast/disk_forecast" in fa["all_rules"]


def test_mcnemar_pairing_and_on_topic_pairing_count_discordant_injections() -> None:
    injs = [_fill_inj(rep) for rep in range(1, 9)]
    alerts = [
        _alert("adaptive", "db-01", i.injected_at + timedelta(seconds=40), "disk_anomaly")
        for i in injs
    ]
    alerts += [
        _alert("adaptive", "db-01", injs[0].injected_at + timedelta(seconds=41), "mem_drift")
    ]
    d = RunData(uuid.uuid4(), "holdout", "detection", "completed", {}, T0, T0 + timedelta(hours=6),
                injs, [], alerts, [], timedelta(seconds=60))  # fmt: skip
    outs = {n: match_arm(d, holdout.arm_alerts(d, s)) for n, s in holdout.ARMS.items()}
    t = holdout.paired_tests(outs, ["fill"])
    ab = t["A-B"]
    assert (ab["only_left"], ab["only_right"], ab["both"], ab["neither"], ab["n"]) == (
        0,
        8,
        0,
        0,
        8,
    )
    assert abs(ab["p"] - 2 * 0.5**8) < 1e-12  # exact two-sided binomial
    assert t["B-C"]["only_left"] == t["B-C"]["only_right"] == 0 and t["B-C"]["p"] == 1.0
    on = holdout.paired_on_topic(outs)["A-B"]
    assert (on["only_left"], on["only_right"], on["n"]) == (0, 8, 8)  # disk_anomaly is on topic


def test_rule_1b_collateral_is_separated_from_the_raw_count() -> None:
    fault = m.Injection(uuid.uuid4(), "cpu", 1, "web-01", "cpu-mem", True, T0 + timedelta(minutes=5),
                        T0 + timedelta(minutes=10), 300)  # fmt: skip
    neg = m.Injection(uuid.uuid4(), "neg_a", 1, "web-01", "none", False, T0 + timedelta(minutes=11),
                      T0 + timedelta(minutes=26), 900)  # fmt: skip
    alerts = [
        _alert(
            "static", "web-01", T0 + timedelta(minutes=12), "cpu_high"
        ),  # 120 s after the fault ended
        _alert("static", "web-01", T0 + timedelta(minutes=20), "cpu_high"),  # genuinely unexplained
    ]
    d = RunData(uuid.uuid4(), "holdout", "detection", "completed", {}, T0, T0 + timedelta(hours=1),
                [fault, neg], [], alerts, [], timedelta(seconds=60))  # fmt: skip
    outs = {n: match_arm(d, holdout.arm_alerts(d, s)) for n, s in holdout.ARMS.items()}
    summary, detail = holdout.fp_rows(d, outs)
    pooled = summary["A"]["negatives"]["pooled"]
    assert pooled["fp_raw"] == 2 and pooled["fp_1b"] == 1  # the aftermath alert is collateral
    assert sorted(x["collateral_1b"] for x in detail) == [False, True]


def test_check_run_refuses_wrong_plan_unfinished_and_interrupted_runs() -> None:
    ok = _run()
    holdout.check_run(ok)  # name holdout, detection, completed, nothing pending
    for change in ({"name": "baseline"}, {"mode": "full"}, {"status": "interrupted"}, {"pending": 2},
                   {"aborted": [(T0, T0 + timedelta(minutes=1), None)]}):  # fmt: skip
        bad = _run()
        for k, v in change.items():
            setattr(bad, k, v)
        try:
            holdout.check_run(bad)
        except ValueError:
            continue
        raise AssertionError(f"check_run accepted {change}")


def test_plan_sha_compares_the_run_hash_with_the_plan_file(tmp_path: Path) -> None:
    plans = tmp_path / "experiments" / "plans"
    plans.mkdir(parents=True)
    (plans / "holdout.yml").write_text("name: holdout\n")
    sha = hashlib.sha256(b"name: holdout\n").hexdigest()
    d = _run()
    d.config = {"plan_sha256": sha}
    assert holdout.plan_sha(d, tmp_path)["equal"] is True
    d.config = {"plan_sha256": "0" * 64}
    assert holdout.plan_sha(d, tmp_path)["equal"] is False


def test_a_forecast_after_the_disk_is_full_has_a_negative_lead_and_is_flagged_not_dropped() -> None:
    start = T0 + timedelta(minutes=20)
    inj = m.Injection(uuid.uuid4(), "fill", 1, "file-01", "disk-trend", True, start,
                      start + timedelta(seconds=FILL_S), FILL_S)  # fmt: skip
    late = _alert("forecast", "file-01", start + timedelta(seconds=FILL_S + 30), "disk_forecast")
    res = holdout.forecast_core(_fill_run([late], inj), _ramp("file-01", start), _fcfg())
    (row,) = res["rows"]
    assert row["lead_to_95_s"] == -30 and row["lead_to_90_s"] < 0 and row["late_95"] is True
    assert (
        res["summary"]["fill"]["late_95"] == 1
        and res["summary"]["fill"]["lead_to_95"]["median"] == -30
    )
