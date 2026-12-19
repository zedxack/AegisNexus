"""Isolation Forest scores shared by the live analyzer and offline replay (ADR 0009).

The live analyzer and replay share feature windows and node scoring.
"""

from datetime import datetime

import numpy as np

from app.analyzer.ml.config import AnomalyConfig
from app.analyzer.ml.features import FEATURE_SPEC_VERSION, Frame, window_features
from app.analyzer.ml.model import NodeModel


def anomaly_scores(
    frame: Frame,
    nm: NodeModel,
    cfg: AnomalyConfig,
    max_gap: float,
    last: int | None = None,
    spec: str = FEATURE_SPEC_VERSION,
) -> tuple[list[tuple[datetime, float]], np.ndarray]:
    """(score series, feature matrix) for the windows ending at the last `last` rows (all rows
    when None). Windows that are too short / contain a hole are skipped (no evidence)."""
    n = len(frame)
    ends = range(n) if last is None else range(max(0, n - last), n)
    idx, x = window_features(frame, cfg.window_seconds, cfg.min_rows, max_gap, list(ends), spec)
    if not idx:
        return [], x
    scores = nm.score(x)
    return [(frame.ts[i], float(s)) for i, s in zip(idx, scores, strict=True)], x
