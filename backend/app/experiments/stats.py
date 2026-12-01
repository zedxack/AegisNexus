"""Descriptive statistics for the evaluation (ADR 0007, section 8). Pure functions, no I/O."""

import math
import random
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

BOOTSTRAP_B = 10_000
Z95 = 1.959963984540054


def percentile(values: Sequence[float], q: float) -> float:
    """Linear interpolation between order statistics (numpy's default 'linear' method):
    h = (n - 1) * q, result = x[floor(h)] + (h - floor(h)) * (x[floor(h) + 1] - x[floor(h)])."""
    if not values:
        raise ValueError("percentile of an empty sample")
    xs = sorted(values)
    h = (len(xs) - 1) * q
    lo = math.floor(h)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (h - lo) * (xs[hi] - xs[lo])


def bootstrap_mean_ci(
    values: Sequence[float], *, seed: int, b: int = BOOTSTRAP_B, level: float = 0.95
) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean (resampling with replacement, seeded)."""
    if not values:
        raise ValueError("bootstrap of an empty sample")
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(b))
    alpha = (1 - level) / 2
    return percentile(means, alpha), percentile(means, 1 - alpha)


def wilson_interval(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a proportion k/n (better than the normal one for small n)."""
    if n <= 0:
        raise ValueError("n must be positive")
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


@dataclass(frozen=True)
class Summary:
    n: int
    mean: float
    median: float
    p95: float
    std: float | None  # sample std (n-1); None for n < 2
    ci_low: float
    ci_high: float
    minimum: float
    maximum: float


def summarize(values: Sequence[float], *, seed: int = 0) -> Summary | None:
    """None for an empty sample (nothing detected: there is no latency to describe)."""
    if not values:
        return None
    lo, hi = bootstrap_mean_ci(values, seed=seed)
    return Summary(
        n=len(values),
        mean=sum(values) / len(values),
        median=percentile(values, 0.5),
        p95=percentile(values, 0.95),
        std=statistics.stdev(values) if len(values) > 1 else None,
        ci_low=lo,
        ci_high=hi,
        minimum=min(values),
        maximum=max(values),
    )
