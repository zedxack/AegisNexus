"""Per-node window features (pure; numpy only). ADR 0009 section 3.

One node = one time-aligned frame of the six measured signals (CPU, RAM, disk read/write
throughput, network rx/tx). For every sample time t a feature vector is built from the trailing
window (t - window_seconds, t]:  mean, std and slope (units per minute) of each signal.
Throughput signals (bytes/s, heavy-tailed) enter as log1p(bytes/s); the multi-NIC ones are summed.

The same functions serve training, live scoring and offline replay, so a training/serving skew is
impossible by construction.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import numpy.typing as npt

FEATURE_SPEC_VERSION = "v1"

# (metric, transform); every label of the metric is summed (net: all NICs; others have one label)
SIGNALS: tuple[tuple[str, str], ...] = (
    ("cpu.percent", "id"),
    ("mem.percent", "id"),
    ("disk.read_bps", "log1p"),
    ("disk.write_bps", "log1p"),
    ("net.rx_bps", "log1p"),
    ("net.tx_bps", "log1p"),
)
STATS = ("mean", "std", "slope")
FEATURE_NAMES: tuple[str, ...] = tuple(f"{m}:{s}" for m, _ in SIGNALS for s in STATS)
SIGNAL_METRICS: frozenset[str] = frozenset(m for m, _ in SIGNALS)

Samples = Mapping[tuple[str, str], Sequence[tuple[datetime, float]]]  # (metric, label) -> series
Matrix = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Frame:
    """Time-aligned signals of one node: row i = sample time ts[i], column j = SIGNALS[j]."""

    ts: list[datetime]
    x: Matrix

    def __len__(self) -> int:
        return len(self.ts)


def build_frame(samples: Samples) -> Frame | None:
    """Inner join of the six signals on the sample timestamp (the agent stamps one collection round
    with one `now`). Rows with a missing signal are dropped. None if nothing is left."""
    per: list[dict[datetime, float]] = []
    for metric, transform in SIGNALS:
        acc: dict[datetime, float] = defaultdict(float)
        seen = False
        for (m, _label), series in samples.items():
            if m != metric:
                continue
            seen = True
            for ts, v in series:
                if np.isfinite(v):
                    acc[ts] += v
        if not seen:
            return None
        if transform == "log1p":
            acc = {ts: float(np.log1p(max(v, 0.0))) for ts, v in acc.items()}
        per.append(acc)
    common = sorted(set.intersection(*(set(d) for d in per)))
    if not common:
        return None
    x = np.array([[d[ts] for d in per] for ts in common], dtype=np.float64)
    return Frame(common, x)


def window_features(
    frame: Frame,
    window_seconds: float,
    min_rows: int,
    max_gap: float,
    ends: Sequence[int] | None = None,
) -> tuple[list[int], Matrix]:
    """Feature rows for the window ending at each index in `ends` (default: all indices).
    A window is valid when it holds >= min_rows rows and no hole larger than max_gap. Returns
    (indices of the valid windows, matrix (len(indices), len(FEATURE_NAMES)))."""
    ts = frame.ts
    t_sec = np.array([t.timestamp() for t in ts])
    idx_out: list[int] = []
    rows: list[Matrix] = []
    for e in range(len(ts)) if ends is None else ends:
        lo = e
        while lo > 0 and t_sec[e] - t_sec[lo - 1] < window_seconds:
            if t_sec[lo] - t_sec[lo - 1] > max_gap:
                break
            lo -= 1
        n = e - lo + 1
        if n < min_rows:
            continue
        # a hole inside the window (the loop above stops at it) must not hide behind a long window
        if lo > 0 and t_sec[e] - t_sec[lo - 1] < window_seconds:
            continue
        w = frame.x[lo : e + 1]
        t = (t_sec[lo : e + 1] - t_sec[e]) / 60.0  # minutes
        tc = t - t.mean()
        mean = w.mean(axis=0)
        std = w.std(axis=0)
        slope = (tc[:, None] * (w - mean)).sum(axis=0) / (tc**2).sum()
        rows.append(np.stack([mean, std, slope], axis=1).reshape(-1))
        idx_out.append(e)
    if not rows:
        return [], np.empty((0, len(FEATURE_NAMES)))
    return idx_out, np.vstack(rows)
