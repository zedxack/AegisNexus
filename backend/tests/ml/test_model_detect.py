"""Isolation Forest wrapper: calibration, multivariate detection, explanation, persistence,
tamper refusal; and decision equivalence live (trailing_run) == replay (RunTracker)."""

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.analyzer.ml import model as mdl
from app.analyzer.ml.config import MlConfigError, load_config
from app.analyzer.ml.features import FEATURE_NAMES, FEATURE_SPEC_VERSION
from app.analyzer.ml.replay import stream_alerts
from app.analyzer.window import should_fire, should_resolve, trailing_run
from app.experiments import matching as m

D = len(FEATURE_NAMES)
T0 = datetime(2026, 1, 1, tzinfo=UTC)
FAST = mdl.TrainParams(n_estimators=60, max_samples=128, threshold_quantile=0.995)


def clean_data(n: int = 600, seed: int = 3) -> np.ndarray:
    """18 features: feature 0 and 3 strongly correlated (cpu.mean ~ mem.mean), the other 16
    constant, so the test isolates the joint (multivariate) structure. With 16 further noisy
    dimensions IF dilutes a 2-feature deviation (a limitation recorded in ADR 0009)."""
    rng = np.random.default_rng(seed)
    base = rng.normal(0, 1, n)
    x = np.zeros((n, D))
    x[:, 0] = 20 + 5 * base + rng.normal(0, 0.3, n)
    x[:, 3] = 40 + 5 * base + rng.normal(0, 0.3, n)
    return x


def fit() -> tuple[mdl.NodeModel, float]:
    nm, thr, _, _ = mdl.fit_node(clean_data(), FAST, val_start=480)
    return nm, thr


def test_clean_validation_data_stays_mostly_below_the_threshold() -> None:
    nm, thr, qs, exceed = mdl.fit_node(clean_data(), FAST, val_start=480)
    assert exceed <= 0.05 and qs["0.5"] < qs["0.99"] <= thr * 1.01 + 1e-9
    assert 0 < thr < 1


def test_multivariate_anomaly_is_found_although_each_signal_is_in_range() -> None:
    nm, thr = fit()
    x = clean_data()
    cpu_lo, cpu_hi = np.percentile(x[:, 0], [2, 98])
    mem_lo, mem_hi = np.percentile(x[:, 3], [2, 98])
    odd = np.median(x, axis=0).copy()
    odd[0], odd[3] = cpu_hi - 1, mem_lo + 1  # both marginally normal, jointly impossible
    assert cpu_lo < odd[0] < cpu_hi and mem_lo < odd[3] < mem_hi
    s_odd = nm.score(odd.reshape(1, -1))[0]
    s_normal = nm.score(np.median(x, axis=0).reshape(1, -1))[0]
    clean = nm.score(x[480:])
    # honest bound: a joint deviation of two marginally-normal features lands above the 90th
    # percentile of clean scores (not necessarily above the alert threshold, which is ~q99.5)
    assert s_odd > np.quantile(clean, 0.9) and s_odd > s_normal + 0.1
    top = mdl.explain(nm, odd, top=2)
    assert {c.feature for c in top} == {FEATURE_NAMES[0], FEATURE_NAMES[3]}
    assert top[0].drop > 0 and "norm." in mdl.describe(top)


def test_training_is_deterministic_for_a_seed() -> None:
    a, _ = fit()
    b, _ = fit()
    probe = clean_data(20, seed=9)
    assert np.array_equal(a.score(probe), b.score(probe))


def test_too_little_data_is_refused() -> None:
    with pytest.raises(mdl.ModelError):
        mdl.fit_node(clean_data(40), FAST, val_start=30)


def manifest(version: str, nodes: dict[str, mdl.NodeInfo]) -> mdl.Manifest:
    import numpy
    import sklearn

    return mdl.Manifest(
        version=version, created_at=T0, feature_spec=FEATURE_SPEC_VERSION,
        feature_names=list(FEATURE_NAMES), window_seconds=120, min_rows=6, max_gap=40,
        params=FAST, sklearn_version=sklearn.__version__, numpy_version=numpy.__version__,
        sources=[], nodes=nodes,
    )  # fmt: skip


def info(thr: float) -> mdl.NodeInfo:
    return mdl.NodeInfo(
        file="web-01.joblib", sha256="", n_train=480, n_val=120, threshold=thr,
        score_quantiles={}, val_exceed_rate=0.0, train_from=T0, val_from=T0, train_to=T0,
    )  # fmt: skip


def test_save_load_roundtrip_current_pointer_and_tamper_refusal(tmp_path: Path) -> None:
    nm, thr = fit()
    v = "20260101T000000Z-deadbeef"
    mdl.save_model(tmp_path, manifest(v, {"web-01": info(thr)}), {"web-01": nm})
    assert mdl.current_version(tmp_path) == v
    loaded = mdl.load_model(tmp_path)
    probe = clean_data(5, seed=4)
    assert np.array_equal(loaded.nodes["web-01"].score(probe), nm.score(probe))
    assert loaded.threshold("web-01") == thr and loaded.threshold("web-01", 0.7) == 0.7
    with pytest.raises(mdl.ModelError, match="already exists"):
        mdl.save_model(tmp_path, manifest(v, {"web-01": info(thr)}), {"web-01": nm})
    (tmp_path / v / "web-01.joblib").write_bytes(b"tampered")
    with pytest.raises(mdl.ModelError, match="sha256"):
        mdl.load_model(tmp_path)


def test_version_and_feature_spec_mismatches_are_refused(tmp_path: Path) -> None:
    nm, thr = fit()
    v = "20260101T000000Z-deadbeef"
    mdl.save_model(tmp_path, manifest(v, {"web-01": info(thr)}), {"web-01": nm})
    p = tmp_path / v / mdl.MANIFEST_FILE
    good = json.loads(p.read_text())
    for key, val, msg in (
        ("sklearn_version", "0.0.1", "retrain"),
        ("feature_spec", "v0", "feature spec"),
    ):
        p.write_text(json.dumps(good | {key: val}))
        with pytest.raises(mdl.ModelError, match=msg):
            mdl.load_model(tmp_path)
    with pytest.raises(mdl.ModelError):
        mdl.load_model(tmp_path / "nowhere")
    with pytest.raises(mdl.ModelError):
        mdl.read_manifest(tmp_path, "../etc")


# ------------------------------------------------------------- live == replay decisions


def live_alerts(breach: list[bool], ts: list[datetime], for_s: int, clear_s: int):  # type: ignore[no-untyped-def]
    """The analyzer's per-cycle logic (trailing_run + should_fire/resolve) at every sample."""
    out, open_at = [], None
    for i, now in enumerate(ts):
        series = [(ts[j], 1.0 if breach[j] else 0.0) for j in range(i + 1)]
        run = trailing_run(series, lambda v: v > 0.5, now, 40)
        if open_at is None and should_fire(run, for_s, 2):
            open_at = len(out)
            out.append([now, None])
        elif open_at is not None and should_resolve(run, clear_s, 2):
            out[open_at][1] = now
            open_at = None
    return [tuple(x) for x in out]


@pytest.mark.parametrize("seed", range(8))
def test_replay_stream_equals_live_trailing_run(seed: int) -> None:
    rng = random.Random(seed)
    ts, t = [], T0
    for _ in range(160):
        t += timedelta(seconds=15 if rng.random() > 0.05 else 60)  # occasional hole
        ts.append(t)
    breach, state = [], False
    for _ in ts:
        if rng.random() < 0.08:
            state = not state
        breach.append(state)
    got = stream_alerts(
        list(zip(ts, breach, strict=True)), rule_key="r", hostname="h", label="", metric="x",
        for_seconds=60, clear_for_seconds=60, max_gap=40, tolerance=2,
    )  # fmt: skip
    assert [(a.started_at, a.resolved_at) for a in got] == live_alerts(breach, ts, 60, 60)


# ------------------------------------------------------------------ config + matcher


def test_deployed_ml_yml_is_valid_and_keys_do_not_collide() -> None:
    p = Path(__file__).resolve().parents[3] / "deploy" / "rules" / "ml.yml"
    cfg = load_config(p, frozenset({"cpu_high"}))
    assert cfg.anomaly and cfg.forecast and cfg.forecast.limit_percent == 95
    with pytest.raises(MlConfigError, match="collides"):
        load_config(p, frozenset({"ml_anomaly"}))


def test_bad_ml_config_is_refused(tmp_path: Path) -> None:
    for body in (
        "ml: {anomaly: {message_uz: '{nope}'}}",
        "ml: {anomaly: {message_uz: x, bogus: 1}}",
        "ml: {forecast: {message_uz: x, metric: nope.metric}}",
        "other: 1",
    ):
        f = tmp_path / "ml.yml"
        f.write_text(body)
        with pytest.raises(MlConfigError):
            load_config(f)


def test_fp_diagnosis_does_not_change_the_raw_count_and_rule_1b_is_separate() -> None:
    import uuid

    inj = m.Injection(uuid.uuid4(), "web_cpu", 1, "web-01", "cpu-sustained", True, T0,
                      T0 + timedelta(seconds=300), 300)  # fmt: skip

    def alert(node: str, after: float) -> m.AlertRec:
        return m.AlertRec(uuid.uuid4(), node, "ml_anomaly", "", "ml",
                          T0 + timedelta(seconds=300 + after), None)  # fmt: skip

    alerts = [alert("web-01", 70), alert("web-01", 500), alert("db-01", -100)]
    out = m.match([inj], alerts, [], tolerance=timedelta(seconds=60), run_start=T0,
                  run_end=T0 + timedelta(hours=1))  # fmt: skip
    assert len(out.false_positives) == 3  # the unchanged rule: all three are FPs
    diag = m.diagnose_false_positives(out, [inj], tolerance=timedelta(seconds=60),
                                      aftermath=timedelta(seconds=120))  # fmt: skip
    by_node = {(d.alert.node, round((d.alert.started_at - T0).total_seconds())): d for d in diag}
    assert by_node[("web-01", 370)].aftermath and not by_node[("web-01", 370)].cross_node
    assert by_node[("db-01", 200)].cross_node
    assert not by_node[("web-01", 800)].aftermath and not by_node[("web-01", 800)].cross_node
    assert m.collateral_count(diag) == 2  # rule 1b: 1 true FP left
