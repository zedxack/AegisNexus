"""Reproduces the false-breach rates quoted in ADR 0008 section 2.3 / adaptive.yml (synthetic
N(50,1) noise, 3000 samples = 12.5 h, 200 seeds)."""

from app.analyzer.adaptive.detectors import SeriesState

from .helpers import cusum_cfg, feed, noise


def _runs_with_false_breach(h: float) -> int:
    cfg = cusum_cfg(h=h)
    return sum(
        any(v.breaching for v in feed(cfg, SeriesState(), [50 + x for x in noise(s, 3000, 1.0)]))
        for s in range(200)
    )


def test_false_breach_rate_vs_h() -> None:
    assert _runs_with_false_breach(8) == 22  # 11 %
    assert _runs_with_false_breach(12) == 0
