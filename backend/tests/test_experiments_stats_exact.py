import pytest

from app.experiments.stats import bootstrap_median_ci, mcnemar_exact, poisson_exact_ci


def test_mcnemar_exact_known_values() -> None:
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(5, 5) == 1.0
    assert mcnemar_exact(0, 5) == pytest.approx(2 / 32)  # 0.0625
    assert mcnemar_exact(5, 0) == pytest.approx(0.0625)
    assert mcnemar_exact(0, 10) == pytest.approx(2 / 1024)
    assert mcnemar_exact(2, 8) == pytest.approx(2 * 56 / 1024)  # (1+10+45)/1024 * 2


def test_poisson_exact_ci_matches_published_garwood_values() -> None:
    # classic table values (95 %): k=0 -> (0, 3.689), 1 -> (0.0253, 5.572), 5 -> (1.623, 11.668),
    # 10 -> (4.795, 18.390)
    for k, lo, hi in [(0, 0.0, 3.689), (1, 0.0253, 5.572), (5, 1.623, 11.668), (10, 4.795, 18.390)]:
        got = poisson_exact_ci(k)
        assert got[0] == pytest.approx(lo, abs=2e-3)
        assert got[1] == pytest.approx(hi, abs=2e-3)


def test_bootstrap_median_ci_brackets_the_median_and_is_seeded() -> None:
    xs = [10.0, 12.0, 11.0, 30.0, 13.0, 12.5]
    a = bootstrap_median_ci(xs, seed=1)
    assert a == bootstrap_median_ci(xs, seed=1)
    assert a[0] <= 12.25 <= a[1]


def test_poisson_exact_ci_large_count_is_stable_and_brackets_k() -> None:
    lo, hi = poisson_exact_ci(100)
    assert 80 < lo < 100 < hi < 125
    lo2, hi2 = poisson_exact_ci(1000)  # exp(-lam) underflows for naive sums
    assert 900 < lo2 < 1000 < hi2 < 1100
