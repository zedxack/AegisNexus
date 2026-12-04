"""FEATURE_SPEC v2 (ADR 0009 section 14): baseline-relative `mean` features. Pure functions."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.analyzer.ml import model as mdl
from app.analyzer.ml.features import (
    BASELINE_ALPHA,
    FEATURE_NAMES,
    FEATURE_NAMES_V2,
    MIN_BASELINE_SECONDS,
    SIGNALS,
    SPEC_V2,
    Frame,
    build_frame,
    ewma_prior,
    feature_names,
    window_features,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def frame_of(levels: list[float], step: float = 15.0) -> Frame:
    ts = [T0 + timedelta(seconds=step * i) for i in range(len(levels))]
    f = build_frame(
        {(m, ""): [(t, v) for t, v in zip(ts, levels, strict=True)] for m, _ in SIGNALS}
    )
    assert f is not None
    return f


def test_names_v2_differ_only_in_the_mean_columns() -> None:
    assert len(FEATURE_NAMES_V2) == len(FEATURE_NAMES) == 18
    for a, b in zip(FEATURE_NAMES, FEATURE_NAMES_V2, strict=True):
        assert (a == b) or (a.endswith(":mean") and b == a[:-4] + "dmean")
    assert feature_names("v1") == FEATURE_NAMES and feature_names(SPEC_V2) == FEATURE_NAMES_V2
    with pytest.raises(ValueError, match="unknown feature spec"):
        feature_names("v3")


def test_ewma_prior_is_causal_and_time_weighted() -> None:
    f = frame_of([10.0, 20.0, 20.0])
    p = ewma_prior(f)
    assert np.allclose(p[0, :2], 10.0) and np.allclose(p[1, :2], 10.0)  # row i sees rows < i only
    assert np.allclose(p[2, :2], 10.0 + BASELINE_ALPHA * 10.0)  # cpu/mem are identity-transformed
    gap = frame_of([10.0, 50.0, 50.0], step=3600.0)  # 1 h gap: alpha = 1-0.99^240 = 0.91
    a = 1.0 - (1.0 - BASELINE_ALPHA) ** 240
    assert np.allclose(ewma_prior(gap)[2, :2], 10.0 + a * 40.0)  # the old state barely counts
    assert ewma_prior(Frame([], np.empty((0, 6)))).shape == (0, 6)


def test_v2_needs_history_and_constant_load_has_zero_residual() -> None:
    n = int((MIN_BASELINE_SECONDS + 600) / 15)
    f = frame_of([40.0] * n)
    idx, x = window_features(f, 120, 6, 40, spec=SPEC_V2)
    first = f.ts[idx[0]]
    assert (first - f.ts[0]).total_seconds() >= MIN_BASELINE_SECONDS  # earlier windows: no evidence
    assert np.allclose(x[:, ::3], 0.0)  # every dmean column is 0 on a flat series
    idx1, x1 = window_features(f, 120, 6, 40)  # v1: raw level, valid from the 6th row
    assert idx1[0] < idx[0] and np.allclose(x1[:, [0, 3]], 40.0)


def test_v2_removes_a_sustained_level_shift_but_keeps_std_and_slope() -> None:
    n = 480
    levels = [10.0] * 240 + [60.0] * 240  # a profile change in the middle of the series
    f = frame_of(levels)
    _, v1 = window_features(f, 120, 6, 40)
    i2, v2 = window_features(f, 120, 6, 40, spec=SPEC_V2)
    pos = {e: k for k, e in enumerate(i2)}
    cols = [c for c in range(18) if c % 3 != 0]  # std + slope are identical in both specs
    idx1, _ = window_features(f, 120, 6, 40)
    for e in i2:
        assert np.allclose(v2[pos[e]][cols], v1[idx1.index(e)][cols])
    step = 240
    just_after = pos[step + 10]  # window straddles/contains the step: large residual
    assert v2[just_after][0] > 20.0
    late = pos[n - 1]  # 240 samples (1 h) after the step the baseline caught up partly
    assert abs(v2[late][0]) < abs(v1[idx1.index(n - 1)][0] - 10.0)
    assert v2[late][0] < v2[just_after][0]


def test_v2_features_of_a_row_do_not_depend_on_later_rows() -> None:
    rng = np.random.default_rng(3)
    levels = list(30 + rng.normal(0, 3, 400))
    full = frame_of(levels)
    cut = frame_of(levels[:300])
    idx_f, x_f = window_features(full, 120, 6, 40, spec=SPEC_V2)
    idx_c, x_c = window_features(cut, 120, 6, 40, spec=SPEC_V2)
    k = len(idx_c)
    assert idx_f[:k] == idx_c and np.allclose(x_f[:k], x_c)  # same function => no train/serve skew


def test_ends_subset_matches_full_run_for_v2() -> None:
    rng = np.random.default_rng(5)
    f = frame_of(list(30 + rng.normal(0, 3, 300)))
    idx, x = window_features(f, 120, 6, 40, spec=SPEC_V2)
    idx2, x2 = window_features(f, 120, 6, 40, ends=idx[-3:], spec=SPEC_V2)
    assert idx2 == idx[-3:] and np.allclose(x2, x[-3:])


def test_unknown_spec_is_rejected_by_window_features() -> None:
    with pytest.raises(ValueError, match="unknown feature spec"):
        window_features(frame_of([1.0] * 20), 120, 6, 40, spec="vX")


def test_v2_model_roundtrip_and_unknown_spec_refused(tmp_path: Path) -> None:
    rng = np.random.default_rng(1)
    params = mdl.TrainParams(n_estimators=20, max_samples=64, seed=1)
    x = rng.normal(0, 1, (300, len(FEATURE_NAMES_V2)))
    nm, thr, _, _ = mdl.fit_node(x, params, val_start=240)
    import sklearn

    def man(spec: str, names: list[str], v: str) -> mdl.Manifest:
        info = mdl.NodeInfo(
            file="web-01.joblib", sha256="", n_train=240, n_val=60, threshold=thr,
            score_quantiles={}, val_exceed_rate=0.0, train_from=T0, val_from=T0, train_to=T0,
        )  # fmt: skip
        return mdl.Manifest(
            version=v, created_at=T0, feature_spec=spec, feature_names=names, window_seconds=120,
            min_rows=6, max_gap=40, params=params, sklearn_version=sklearn.__version__,
            numpy_version=np.__version__, sources=[], nodes={"web-01": info},
        )  # fmt: skip

    v = "20260101T000000Z-aaaaaaaa"
    mdl.save_model(tmp_path, man(SPEC_V2, list(FEATURE_NAMES_V2), v), {"web-01": nm})
    assert mdl.load_model(tmp_path).manifest.feature_spec == SPEC_V2
    # a v2 manifest that carries the v1 names (or vice versa) is refused
    v2 = "20260101T000000Z-bbbbbbbb"
    mdl.save_model(tmp_path, man(SPEC_V2, list(FEATURE_NAMES), v2), {"web-01": nm})
    with pytest.raises(mdl.ModelError, match="feature spec"):
        mdl.load_model(tmp_path, v2)
    v3 = "20260101T000000Z-cccccccc"
    mdl.save_model(tmp_path, man("v9", list(FEATURE_NAMES), v3), {"web-01": nm})
    with pytest.raises(mdl.ModelError, match="feature spec"):
        mdl.load_model(tmp_path, v3)


def test_explain_uses_the_given_feature_names() -> None:
    rng = np.random.default_rng(2)
    params = mdl.TrainParams(n_estimators=20, max_samples=64, seed=1)
    nm, _, _, _ = mdl.fit_node(rng.normal(0, 1, (300, 18)), params, val_start=240)
    probe = np.zeros(18)
    probe[0] = 50.0
    top = mdl.explain(nm, probe, 1, FEATURE_NAMES_V2)
    assert top[0].feature == FEATURE_NAMES_V2[0] and top[0].feature.endswith(":dmean")
