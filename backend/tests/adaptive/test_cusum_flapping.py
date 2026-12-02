import random
from datetime import timedelta

import pytest

from app.analyzer.adaptive.detectors import SeriesState, step

from .helpers import GAP, MAX_FREEZE, STEP, cusum_cfg, ewma_cfg, feed, flap_cfg, noise


def _warm(cfg, seed: int = 21, n: int = 300, level: float = 50.0, sd: float = 1.0) -> SeriesState:
    st = SeriesState()
    feed(cfg, st, [level + x for x in noise(seed, n, sd)])
    return st


def test_cusum_ignores_stationary_noise_across_seeds() -> None:
    cfg = cusum_cfg()
    for seed in range(30, 38):
        vs = feed(cfg, SeriesState(), [50 + x for x in noise(seed, 3000, 1.0)])
        assert not any(v.breaching for v in vs), seed


def test_cusum_detects_a_slow_ramp() -> None:
    cfg = cusum_cfg()
    st = _warm(cfg)
    ramp = [50 + 0.1 * i + x for i, x in enumerate(noise(22, 200, 1.0))]  # +0.1 per 15 s
    vs = feed(cfg, st, ramp)
    first = next(i for i, v in enumerate(vs) if v.breaching)
    assert first < 100  # detected well before the ramp has climbed 10 points
    assert vs[first].value < 62


def test_slow_ramp_is_absorbed_by_fast_ewma_but_caught_by_cusum() -> None:
    # The reason the CUSUM exists: an EWMA with a moderate alpha tracks a slow ramp.
    data = [50 + x for x in noise(23, 300, 1.0)]
    ramp = [50 + 0.1 * i + x for i, x in enumerate(noise(24, 300, 1.0))]
    ew = ewma_cfg(alpha=0.05, k=4, min_sigma=1.0, warmup_samples=100, min_value=0)
    st_e = SeriesState()
    feed(ew, st_e, data)
    assert not any(v.breaching for v in feed(ew, st_e, ramp))
    cu = cusum_cfg()
    st_c = SeriesState()
    feed(cu, st_c, data)
    assert any(v.breaching for v in feed(cu, st_c, ramp))


def test_cusum_is_one_sided_a_downward_ramp_does_not_alarm() -> None:
    cfg = cusum_cfg()
    st = _warm(cfg)
    down = [50 - 0.1 * i + x for i, x in enumerate(noise(25, 200, 1.0))]
    assert not any(v.breaching for v in feed(cfg, st, down))


def test_cusum_warmup_and_min_value() -> None:
    cfg = cusum_cfg(warmup_samples=100)
    vs = feed(cfg, SeriesState(), [50.0] * 50 + [90.0] * 20)
    assert not any(v.breaching for v in vs)  # still warming up
    low = cusum_cfg(min_value=95)
    st = _warm(low)
    assert not any(v.breaching for v in feed(low, st, [50 + 0.2 * i for i in range(100)]))


def test_cusum_score_is_capped_and_decays_after_recovery() -> None:
    cfg = cusum_cfg()
    st = _warm(cfg)
    feed(cfg, st, [80.0] * 100)
    assert st.score <= cfg.cap_multiple * cfg.h + 1e-9
    vs = feed(cfg, st, [50 + x for x in noise(26, 120, 1.0)])
    assert vs[0].breaching and not vs[-1].breaching  # bounded recovery time


def test_cusum_slow_baseline_is_not_poisoned_by_the_drift() -> None:
    cfg = cusum_cfg()
    st = _warm(cfg)
    before = st.main.mean
    feed(cfg, st, [50 + 0.1 * i for i in range(150)])  # ramps to +15
    assert st.main.mean - before < 4  # a naive slow EWMA would also have drifted; frozen => small


def test_cusum_baseline_adapts_after_the_freeze_cap() -> None:
    cfg = cusum_cfg(alpha_slow=0.05)
    st = _warm(cfg)
    feed(cfg, st, [70.0] * 400, max_freeze=300)
    assert st.main.mean > 65


# ------------------------------------------------------------------------------ flapping


def _sample(period_up: float, period_down: float, seconds: float) -> list[float]:
    """service.up sampled every 15 s from a service that is up `period_up` s, down `period_down`."""
    cyc = period_up + period_down
    return [1.0 if (i * STEP) % cyc < period_up else 0.0 for i in range(int(seconds / STEP))]


def test_flapping_fires_on_repeated_up_down_transitions() -> None:
    cfg = flap_cfg(window_seconds=300, min_transitions=4)
    st = SeriesState()
    vs = feed(cfg, st, [1, 1, 0, 1, 0, 1, 1])  # 4 flips
    assert [v.breaching for v in vs] == [False, False, False, False, False, True, True]
    assert vs[-1].value == 4


def test_a_single_outage_is_not_flapping() -> None:
    cfg = flap_cfg()
    vs = feed(cfg, SeriesState(), [1.0] * 10 + [0.0] * 10 + [1.0] * 10)  # down once, up once
    assert vs[-1].value == 2 and not any(v.breaching for v in vs)


def test_twenty_second_cycles_are_caught_though_service_down_needs_30_s() -> None:
    cfg = flap_cfg(window_seconds=300, min_transitions=4)
    vs = feed(cfg, SeriesState(), _sample(20, 20, 300))
    assert any(v.breaching for v in vs)
    # the static rule (30 s of continuous 0) could never fire: no 3 consecutive zero samples
    zeros = _sample(20, 20, 300)
    assert "0.0, 0.0, 0.0" not in str([float(x) for x in zeros])


def test_flapping_clears_when_transitions_leave_the_window() -> None:
    cfg = flap_cfg(window_seconds=120, min_transitions=4)
    st = SeriesState()
    feed(cfg, st, [1, 0, 1, 0, 1])
    assert st.run.breaching
    feed(cfg, st, [1.0] * 12)  # 180 s stable > window
    assert not st.run.breaching and st.run.clears(60, 2)


def test_flip_across_a_data_gap_is_not_counted() -> None:
    cfg = flap_cfg(min_transitions=2)
    st = SeriesState()
    feed(cfg, st, [1.0] * 3)
    t = st.last_ts + timedelta(seconds=GAP * 3)
    v = step(cfg, st, t, 0.0, alert_firing=False, max_gap=GAP, max_freeze=MAX_FREEZE)
    assert v is not None and v.value == 0  # unobservable flip


def test_flapping_old_transitions_pruned() -> None:
    cfg = flap_cfg(window_seconds=60, min_transitions=3)
    st = SeriesState()
    feed(cfg, st, [1, 0, 1, 0, 1, 1, 1, 1, 1, 1, 1])
    assert st.transitions == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_stable_service_never_flaps(seed: int) -> None:
    rng = random.Random(seed)
    vals = [1.0 if rng.random() > 0.0 else 0.0 for _ in range(500)]
    assert not any(v.breaching for v in feed(flap_cfg(), SeriesState(), vals))
