"""Statistics with hand-computed expectations (ADR 0007 section 8)."""

import math

import pytest

from app.experiments.stats import bootstrap_mean_ci, percentile, summarize, wilson_interval


def test_percentile_linear_interpolation() -> None:
    xs = [1, 2, 3, 4, 5]
    assert percentile(xs, 0.5) == 3
    assert percentile(xs, 0.95) == pytest.approx(4.8)  # h = 4*0.95 = 3.8 -> 4 + 0.8*(5-4)
    assert percentile([10, 20, 30, 40], 0.5) == 25  # h = 1.5
    assert percentile([7], 0.95) == 7
    assert percentile([5, 1, 3], 0.0) == 1  # unsorted input


def test_percentile_empty() -> None:
    with pytest.raises(ValueError):
        percentile([], 0.5)


def test_wilson_five_of_five_and_zero_of_five() -> None:
    lo, hi = wilson_interval(5, 5)
    assert lo == pytest.approx(0.5655, abs=1e-3)  # hand: centre .78277 - half .21725
    assert hi == 1.0
    lo0, hi0 = wilson_interval(0, 5)
    assert lo0 == 0.0
    assert hi0 == pytest.approx(0.4345, abs=1e-3)  # symmetric to 5/5
    lo2, hi2 = wilson_interval(1, 2)
    assert (lo2 + hi2) / 2 == pytest.approx(0.5, abs=1e-9)


def test_summary_values() -> None:
    s = summarize([1, 2, 3, 4, 5], seed=1)
    assert s is not None
    assert (s.n, s.mean, s.median) == (5, 3, 3)
    assert s.p95 == pytest.approx(4.8)
    assert s.std == pytest.approx(math.sqrt(2.5))  # sample std (n-1)
    assert s.minimum == 1 and s.maximum == 5
    assert s.ci_low <= 3 <= s.ci_high


def test_summary_single_and_empty() -> None:
    one = summarize([42.0])
    assert one is not None and one.std is None and one.ci_low == one.ci_high == 42.0
    assert summarize([]) is None


def test_bootstrap_is_seeded_and_bounded() -> None:
    xs = [10.0, 12.0, 11.0, 30.0, 9.0]
    a = bootstrap_mean_ci(xs, seed=7, b=500)
    assert a == bootstrap_mean_ci(xs, seed=7, b=500)
    assert min(xs) <= a[0] <= a[1] <= max(xs)
    const = bootstrap_mean_ci([4.0, 4.0, 4.0], seed=1, b=100)
    assert const == (4.0, 4.0)
