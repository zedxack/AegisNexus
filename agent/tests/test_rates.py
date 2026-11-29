from aegis_agent.rates import RateTracker


def test_rate_from_counter_deltas() -> None:
    r = RateTracker()
    assert r.update("net:eth0", 1_000, now=100.0) is None  # first observation: no rate
    assert r.update("net:eth0", 4_000, now=115.0) == 200.0  # 3000 bytes / 15 s
    assert r.update("net:eth0", 4_000, now=130.0) == 0.0


def test_keys_are_independent() -> None:
    r = RateTracker()
    r.update("a", 0, 0.0)
    r.update("b", 0, 0.0)
    assert r.update("a", 100, 10.0) == 10.0
    assert r.update("b", 500, 10.0) == 50.0


def test_counter_reset_yields_no_rate_and_rebaselines() -> None:
    r = RateTracker()
    r.update("x", 10_000, 0.0)
    assert r.update("x", 50, 15.0) is None  # counter went backwards (reboot/wrap)
    assert r.update("x", 350, 30.0) == 20.0  # recovered from the new baseline


def test_no_time_progress_yields_none() -> None:
    r = RateTracker()
    r.update("x", 1, 5.0)
    assert r.update("x", 2, 5.0) is None
