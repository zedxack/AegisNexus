"""Pairing + McNemar plumbing of the Stage 8 A-vs-B comparison (hand-made outcomes; the maths of
the statistics lives in test_experiments_stats_exact.py)."""

import uuid
from datetime import UTC, datetime, timedelta

from app.experiments import matching as m
from app.experiments.compare import pair, rate_ci

T0 = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def _out(spec: list[tuple[str, int, bool, bool]]) -> m.MatchOutcome:
    """spec: (scenario, repetition, subtle, detected)."""
    res = []
    for i, (key, rep, subtle, det) in enumerate(spec):
        at = T0 + timedelta(minutes=10 * i)
        inj = m.Injection(uuid.uuid4(), key, rep, "web-01", "cpu", subtle, at,
                          at + timedelta(minutes=5), 300)  # fmt: skip
        r = m.InjectionResult(inj)
        if det:
            r.matched.append(m.AlertRec(uuid.uuid4(), "web-01", "x", "", "adaptive", at, None))
        res.append(r)
    return m.MatchOutcome(res, [], [], [])


def test_pairing_only_counts_injections_present_in_both_arms() -> None:
    a = _out(
        [
            ("s1", 1, True, False),
            ("s1", 2, True, False),
            ("o1", 1, False, True),
            ("only_a", 1, True, True),
        ]
    )
    b = _out(
        [
            ("s1", 1, True, True),
            ("s1", 2, True, False),
            ("o1", 1, False, True),
            ("only_b", 1, True, True),
        ]
    )
    p, rows = pair(a, b)
    assert (p.both, p.only_a, p.only_b, p.neither, p.n) == (1, 0, 1, 1, 3)
    assert [r[:2] for r in rows] == [("o1", 1), ("s1", 1), ("s1", 2)]
    ps, _ = pair(a, b, subtle=True)
    assert (ps.only_b, ps.n) == (1, 2)
    assert p.p == 1.0  # one discordant pair: 2 * P(X <= 0) = 1
    big = pair(
        _out([(f"s{i}", 1, True, False) for i in range(8)]),
        _out([(f"s{i}", 1, True, True) for i in range(8)]),
    )[0]
    assert (big.only_b, big.only_a) == (8, 0) and abs(big.p - 2 / 256) < 1e-12


def test_rate_ci_zero_events_has_zero_lower_bound() -> None:
    rate, lo, hi = rate_ci(0, 5.0)
    assert (rate, lo) == (0.0, 0.0)
    assert abs(hi - 3.689 / 5.0) < 1e-3
