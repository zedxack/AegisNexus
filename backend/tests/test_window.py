from datetime import UTC, datetime, timedelta

from app.analyzer.window import should_fire, should_resolve, trailing_run

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
GAP = 40


def series(values: list[float], end: datetime = NOW, step: float = 15):
    n = len(values)
    return [(end - timedelta(seconds=step * (n - 1 - i)), v) for i, v in enumerate(values)]


def hot(v: float) -> bool:
    return v > 90


def test_sustained_breach_fires_with_first_breach_ts() -> None:
    run = trailing_run(series([95, 96, 97, 98, 99]), hot, NOW, GAP)  # spans 60 s
    assert should_fire(run, 60)
    assert run.start == NOW - timedelta(seconds=60)


def test_run_just_short_of_window_does_not_fire() -> None:
    run = trailing_run(series([95, 96, 97, 98]), hot, NOW, GAP)  # spans 45 s
    assert not should_fire(run, 60)


def test_single_spike_does_not_fire() -> None:
    run = trailing_run(series([5, 5, 5, 99]), hot, NOW, GAP)
    assert not should_fire(run, 60)
    run = trailing_run(series([99, 99, 5, 5, 5]), hot, NOW, GAP)  # spike already over
    assert not should_fire(run, 60) and run is not None and not run.breaching


def test_one_clear_sample_inside_window_breaks_the_run() -> None:
    run = trailing_run(series([99, 99, 99, 5, 99, 99, 99]), hot, NOW, GAP)
    assert run.start == NOW - timedelta(seconds=30)
    assert not should_fire(run, 60)


def test_gap_in_data_does_not_fire() -> None:
    # 5 breaching samples, but a 60 s hole in the middle: samples at -150..-120 and -45..0
    s = series([99, 99, 99], end=NOW - timedelta(seconds=120)) + series([99, 99, 99, 99])
    run = trailing_run(s, hot, NOW, GAP)
    assert run.start == NOW - timedelta(seconds=45)  # run restarted after the gap
    assert not should_fire(run, 60)


def test_stale_series_yields_no_verdict() -> None:
    old = series([99, 99, 99, 99, 99], end=NOW - timedelta(seconds=GAP + 1))
    assert trailing_run(old, hot, NOW, GAP) is None
    assert not should_fire(None, 60) and not should_resolve(None, 0)
    assert trailing_run([], hot, NOW, GAP) is None


def test_hysteresis_resolve_needs_sustained_clear() -> None:
    assert not should_resolve(trailing_run(series([99, 99, 5]), hot, NOW, GAP), 30)
    assert should_resolve(trailing_run(series([99, 5, 5, 5]), hot, NOW, GAP), 30)
    assert not should_resolve(trailing_run(series([5, 5, 5, 99]), hot, NOW, GAP), 30)  # relapse


def test_clear_for_zero_resolves_on_one_fresh_clear_sample() -> None:
    assert should_resolve(trailing_run(series([99, 99, 5]), hot, NOW, GAP), 0)


def test_timestamp_jitter_tolerance_does_not_delay_a_30s_rule_but_keeps_missing_samples_out() -> (
    None
):
    jittered = [  # 3 samples nominally 30 s apart, really 29.6 s
        (NOW - timedelta(seconds=29.6), 99.0),
        (NOW - timedelta(seconds=14.8), 99.0),
        (NOW, 99.0),
    ]
    run = trailing_run(jittered, hot, NOW, GAP)
    assert not should_fire(run, 30)  # strict: misses by 0.4 s
    assert should_fire(run, 30, tolerance=2.0)
    # a missing sample (45 s needed for 4 samples, 30 s seen) is never rescued by the tolerance
    short = trailing_run(series([99, 99, 99, 99]), hot, NOW, GAP)  # spans 45 s
    assert not should_fire(short, 60, tolerance=2.0)
    assert not should_resolve(trailing_run(series([99, 5, 5]), hot, NOW, GAP), 60, 2.0)
