"""Isolation Forest per node: training, calibration, persistence, scoring, explanation (ADR 0009).

Model directory layout (ML_MODEL_DIR):
    CURRENT                      name of the active version (a one-line text file)
    <version>/manifest.json      everything needed to audit/reproduce the model (see Manifest)
    <version>/<hostname>.joblib  one fitted IsolationForest + reference statistics per node

Loading a model verifies the sha256 of every file against the manifest (a joblib file is a pickle:
it must never be loaded unverified), the feature spec, and the scikit-learn/numpy versions.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import numpy.typing as npt
import sklearn
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sklearn.ensemble import IsolationForest

from app.analyzer.ml.features import FEATURE_NAMES, SPECS

Matrix = npt.NDArray[np.float64]
CURRENT_FILE = "CURRENT"
MANIFEST_FILE = "manifest.json"
VERSION_PATTERN = r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$"
QUANTILES = (0.5, 0.9, 0.99, 0.995, 0.999)


class ModelError(Exception):
    pass


class TrainParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n_estimators: int = Field(default=200, ge=10, le=2000)
    max_samples: int = Field(default=256, ge=16)
    # sklearn's `contamination` only moves its own decision offset; we calibrate the alert
    # threshold ourselves on held-out CLEAN scores (threshold_quantile), so it stays "auto".
    contamination: str = "auto"
    threshold_quantile: float = Field(default=0.995, gt=0.5, lt=1)
    val_fraction: float = Field(default=0.2, gt=0, lt=0.5)
    seed: int = 20260101


class NodeInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str
    sha256: str
    n_train: int
    n_val: int
    threshold: float  # alert when anomaly score > threshold
    score_quantiles: dict[str, float]  # of the held-out clean windows
    val_exceed_rate: float  # share of validation windows above the threshold (sanity)
    train_from: datetime
    val_from: datetime  # rows with ts >= val_from calibrated the threshold (out-of-sample)
    train_to: datetime


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(pattern=VERSION_PATTERN)
    created_at: datetime
    feature_spec: str
    feature_names: list[str]
    window_seconds: float
    min_rows: int
    max_gap: float
    params: TrainParams
    sklearn_version: str
    numpy_version: str
    sources: list[dict[str, Any]]  # which clean data (runs/windows) the model saw; free-form audit
    nodes: dict[str, NodeInfo]


@dataclass
class NodeModel:
    forest: IsolationForest
    median: Matrix  # per-feature training median (the "normal" value, for explanations)
    scale: Matrix  # per-feature robust spread (MAD*1.4826, floored)

    def score(self, x: Matrix) -> Matrix:
        """Anomaly score in (0, 1]: higher = more anomalous (-score_samples)."""
        return np.asarray(-self.forest.score_samples(x), dtype=np.float64)


@dataclass(frozen=True)
class Contribution:
    feature: str
    drop: float  # score decrease when this feature is replaced by its training median
    value: float
    normal: float
    z: float  # (value - normal) / robust spread


def _robust(x: Matrix) -> tuple[Matrix, Matrix]:
    med = np.median(x, axis=0)
    mad = np.median(np.abs(x - med), axis=0) * 1.4826
    spread = np.maximum(mad, np.maximum(np.abs(med) * 0.01, 1e-6))
    return med, spread


def fit_node(
    x: Matrix, params: TrainParams, val_start: int
) -> tuple[NodeModel, float, dict[str, float], float]:
    """Fit on x[:val_start], calibrate on x[val_start:] (chronological split, caller purges the
    overlap). Returns (model, threshold, score quantiles on the validation part, exceed rate)."""
    train, val = x[:val_start], x[val_start:]
    if len(train) < 50 or len(val) < 20:
        raise ModelError(f"too little clean data: {len(train)} train / {len(val)} validation rows")
    forest = IsolationForest(
        n_estimators=params.n_estimators,
        max_samples=min(params.max_samples, len(train)),
        contamination="auto",
        random_state=params.seed,
        n_jobs=1,
    ).fit(train)
    med, spread = _robust(train)
    nm = NodeModel(forest, med, spread)
    vs = nm.score(val)
    thr = float(np.quantile(vs, params.threshold_quantile))
    qs = {str(q): float(np.quantile(vs, q)) for q in QUANTILES}
    return nm, thr, qs, float((vs > thr).mean())


def explain(
    nm: NodeModel, x: Matrix, top: int = 3, names: Sequence[str] = FEATURE_NAMES
) -> list[Contribution]:
    """Counterfactual attribution for ONE feature vector: replace each feature in turn by its
    training median and report how much the anomaly score drops (largest drops first). Works for
    multivariate anomalies: the features that jointly make the window unusual all show a drop."""
    base = float(nm.score(x.reshape(1, -1))[0])
    variants = np.tile(x, (len(x), 1))
    variants[np.arange(len(x)), np.arange(len(x))] = nm.median
    drops = base - nm.score(variants)
    z = (x - nm.median) / nm.scale
    order = np.argsort(-drops)[:top]
    return [
        Contribution(names[i], float(drops[i]), float(x[i]), float(nm.median[i]), float(z[i]))
        for i in order
    ]


def describe(contribs: list[Contribution]) -> str:
    """Short text for the alert message: "cpu.percent:mean 62 (norm. 18), mem.percent:mean ..."."""
    return ", ".join(f"{c.feature} {c.value:.3g} (norm. {c.normal:.3g})" for c in contribs)


# ------------------------------------------------------------------------------ persistence


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make_version(digest: str, now: datetime | None = None) -> str:
    return f"{(now or datetime.now(UTC)):%Y%m%dT%H%M%SZ}-{digest[:8]}"


def save_model(
    root: Path,
    manifest: Manifest,
    models: dict[str, NodeModel],
    *,
    activate: bool = True,
) -> Path:
    d = root / manifest.version
    if d.exists():
        raise ModelError(f"{d} already exists")
    d.mkdir(parents=True)
    for host, nm in models.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", host):
            raise ModelError(f"unsafe hostname {host!r} for a file name")
        p = d / manifest.nodes[host].file
        joblib.dump(nm, p, compress=3)
        manifest.nodes[host].sha256 = sha256_file(p)
    (d / MANIFEST_FILE).write_text(manifest.model_dump_json(indent=2) + "\n")
    if activate:
        (root / CURRENT_FILE).write_text(manifest.version + "\n")
    return d


def current_version(root: Path) -> str | None:
    p = root / CURRENT_FILE
    if not p.exists():
        return None
    v = p.read_text().strip()
    if not re.fullmatch(VERSION_PATTERN, v):
        raise ModelError(f"{p}: {v!r} is not a model version")
    return v


@dataclass
class LoadedModel:
    manifest: Manifest
    nodes: dict[str, NodeModel]

    def threshold(
        self, host: str, override: float | None = None, quantile: float | None = None
    ) -> float:
        if override is not None:
            return override
        info = self.manifest.nodes[host]
        if quantile is not None:
            return info.score_quantiles[str(quantile)]
        return info.threshold


def read_manifest(root: Path, version: str) -> Manifest:
    if not re.fullmatch(VERSION_PATTERN, version):
        raise ModelError(f"{version!r} is not a model version")
    p = root / version / MANIFEST_FILE
    try:
        return Manifest.model_validate(json.loads(p.read_text()))
    except (OSError, ValueError, ValidationError) as e:
        raise ModelError(f"cannot read manifest {p}: {e}") from e


def load_model(root: Path, version: str | None = None) -> LoadedModel:
    version = version or current_version(root)
    if version is None:
        raise ModelError(f"no active model in {root} (no {CURRENT_FILE} file; run `ml train`)")
    m = read_manifest(root, version)
    if m.feature_spec not in SPECS or m.feature_names != list(SPECS[m.feature_spec]):
        raise ModelError(f"model {version}: feature spec differs from the code; retrain")
    if m.sklearn_version != sklearn.__version__ or m.numpy_version != np.__version__:
        raise ModelError(
            f"model {version} was trained with scikit-learn {m.sklearn_version} / numpy "
            f"{m.numpy_version}, this is {sklearn.__version__} / {np.__version__}; retrain"
        )
    nodes: dict[str, NodeModel] = {}
    for host, info in m.nodes.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.joblib", info.file):
            raise ModelError(f"manifest names an unsafe model file {info.file!r}")
        p = root / version / info.file
        if sha256_file(p) != info.sha256:
            raise ModelError(f"{p}: sha256 differs from the manifest (file changed); refusing")
        obj = joblib.load(p)
        if not isinstance(obj, NodeModel):
            raise ModelError(f"{p}: not a NodeModel")
        nodes[host] = obj
    return LoadedModel(m, nodes)
