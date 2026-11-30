import json
import math
from datetime import timedelta

import pytest

from app.analyzer.adaptive.detectors import SeriesState, bucket_of, step
from app.analyzer.adaptive.ewma import Ewma

from .helpers import GAP, MAX_FREEZE, T0, ewma_cfg, feed, noise, seasonality


def test_ewma_matches_hand_computation() -> None:
    e = Ewma()
    for x in (10, 12, 14):
        e.update(x, alpha=0.5)
    # x=12: d=2, incr=1 -> mean 11, var=.5*(0+2*1)=1 ; x=14: d=3, incr=1.5 -> mean 12.5,
    # var=.5*(1+3*1.5)=2.75
    assert e.mean == pytest.approx(12.5)
    assert e.var == pytest.approx(2.75)
    assert e.n == 3


def test_ewma_warmup_uses_running_average_weight() -> None:
    e = Ewma()
    for x in (10, 12, 14):
        e.update(x, alpha=0.1)
    # x=12: a=max(.1,1/2)=.5 -> mean 11, var 1.0 ; x=14: a=max(.1,1/3)=1/3, d=3, incr=1
    # -> mean 12, var=(2/3)*(1+3*1)=8/3
    assert e.mean == pytest.approx(12.0)
    assert e.var == pytest.approx(8 / 3)


def test_ewma_converges_to_stationary_mean_and_std() -> None:
    e = Ewma()
    for x in noise(1, 3000, 2.0):
        e.update(50 + x, alpha=0.02)
    assert e.mean == pytest.approx(50, abs=0.8)
    assert e.std == pytest.approx(2.0, rel=0.25)


def test_json_roundtrip_is_exact() -> None:
    e = Ewma(1.5, 0.25, 7)
    assert Ewma.from_json(json.loads(json.dumps(e.to_json()))) == e


def test_sigma_floor_stops_alarms_on_a_flat_series() -> None:
    flat = [20.0] * 80 + [20.0 + 0.5]  # observed sigma ~0, a 0.5 blip
    cfg = ewma_cfg(k=4, min_sigma=2.0, warmup_samples=50, min_value=0)
    assert not feed(cfg, SeriesState(), flat)[-1].breaching
    # without a meaningful floor the same blip is a "4-sigma event"
    tiny = ewma_cfg(k=4, min_sigma=1e-6, warmup_samples=50)
    assert feed(tiny, SeriesState(), flat)[-1].breaching


def test_absolute_floors_min_value_and_min_delta() -> None:
    idle = [1.0 + x * 0.01 for x in noise(2, 100, 1.0)] + [25.0]  # idle CPU jumps 1 -> 25
    plain = ewma_cfg(min_sigma=0.5)
    assert feed(plain, SeriesState(), idle)[-1].breaching
    assert not feed(ewma_cfg(min_sigma=0.5, min_value=30), SeriesState(), idle)[-1].breaching
    assert not feed(ewma_cfg(min_sigma=0.5, min_delta=30), SeriesState(), idle)[-1].breaching


def test_warmup_blocks_firing() -> None:
    cfg = ewma_cfg(warmup_samples=50)
    vs = feed(cfg, SeriesState(), [10.0] * 30 + [95.0])
    assert not vs[-1].ready and not vs[-1].breaching
    vs = feed(cfg, SeriesState(), [10.0] * 60 + [95.0])
    assert vs[-1].ready and vs[-1].breaching


def test_sustained_window_single_spike_never_fires_level_shift_does() -> None:
    cfg = ewma_cfg(for_seconds=60)
    st = SeriesState()
    feed(cfg, st, [20 + x for x in noise(3, 100, 1.0)])
    feed(cfg, st, [90.0])  # one spike
    assert not st.run.fires(60, 2)
    feed(cfg, st, [20.0] * 3)
    feed(cfg, st, [90.0] * 4)  # 4 samples = 45 s span
    assert not st.run.fires(60, 2)
    feed(cfg, st, [90.0])  # 5th sample = 60 s span
    assert st.run.fires(60, 2)


def test_stationary_noise_has_no_alarms_across_seeds() -> None:
    cfg = ewma_cfg(k=4, alpha=0.02, min_sigma=1.0, warmup_samples=100)
    for seed in (11, 12, 13, 14, 15):
        vs = feed(cfg, SeriesState(), [40 + x for x in noise(seed, 2000, 2.0)])
        assert not any(v.breaching for v in vs), seed


def test_baseline_is_frozen_during_an_anomaly() -> None:
    cfg = ewma_cfg(alpha=0.05)
    st = SeriesState()
    feed(cfg, st, [20 + x for x in noise(4, 150, 1.0)])
    before = st.main.mean
    vs = feed(cfg, st, [80.0] * 60)  # 15 min of fault
    assert all(v.breaching for v in vs)
    assert st.main.mean == pytest.approx(before)  # poisoned would be ~ 20 + 60*(1-.95**60)... >70
    # what an unprotected EWMA would have learned:
    naive = Ewma(before, st.main.var, st.main.n)
    for _ in range(60):
        naive.update(80.0, 0.05)
    assert naive.mean > 70


def test_baseline_is_frozen_while_an_alert_fires_even_if_samples_look_normal() -> None:
    cfg = ewma_cfg(alpha=0.5)
    st = SeriesState()
    feed(cfg, st, [20 + x for x in noise(5, 100, 1.0)])
    mean, n = st.main.mean, st.main.n
    feed(cfg, st, [60.0] * 5, alert_firing=True)
    assert (st.main.mean, st.main.n) == (mean, n)


def test_freeze_is_bounded_a_permanent_shift_becomes_the_new_normal() -> None:
    cfg = ewma_cfg(alpha=0.2)
    st = SeriesState()
    feed(cfg, st, [20 + x for x in noise(6, 100, 1.0)])
    vs = feed(cfg, st, [60 + x for x in noise(7, 400, 1.0)], max_freeze=300)
    assert vs[0].breaching and not vs[-1].breaching  # adopted after the freeze cap
    assert st.main.mean > 50


def test_duplicate_and_out_of_order_samples_are_ignored() -> None:
    cfg = ewma_cfg()
    st = SeriesState()
    feed(cfg, st, [20.0] * 5)
    n = st.main.n
    assert step(cfg, st, T0, 99.0, alert_firing=False, max_gap=GAP, max_freeze=MAX_FREEZE) is None
    assert st.main.n == n


def test_bucket_of_is_phase_based_and_clamped() -> None:
    assert bucket_of(T0, 600, 4) == 0
    assert bucket_of(T0 + timedelta(seconds=149), 600, 4) == 0
    assert bucket_of(T0 + timedelta(seconds=150), 600, 4) == 1
    assert bucket_of(T0 + timedelta(seconds=599), 600, 4) == 3
    assert bucket_of(T0 + timedelta(seconds=600), 600, 4) == 0  # next cycle


def _day_night(cycles: int, seed: int) -> list[float]:
    """period 600 s / 4 buckets / 40 samples per cycle: buckets 0-1 'night' 20 %, 2-3 'day' 60 %."""
    n = noise(seed, 40 * cycles, 1.0)
    return [(20.0 if (i % 40) < 20 else 60.0) + n[i] for i in range(40 * cycles)]


def test_seasonality_catches_an_anomaly_the_global_baseline_cannot_see() -> None:
    seasonal = ewma_cfg(seasonality=seasonality(), min_sigma=2.0, warmup_samples=100)
    flat = ewma_cfg(min_sigma=2.0, warmup_samples=100)
    data = _day_night(12, seed=8)
    st_s, st_f = SeriesState(), SeriesState()
    feed(seasonal, st_s, data)
    feed(flat, st_f, data)
    # next cycle starts at 'night' (expected 20). A value of 45 is normal for the day, not now.
    vs = feed(seasonal, st_s, [45.0])[-1]
    vf = feed(flat, st_f, [45.0])[-1]
    assert vs.breaching and vs.baseline == pytest.approx(20, abs=3)
    assert not vf.breaching  # global mean ~40, sigma ~20 swallows it
    # and the daytime level itself (60) is normal once the cycle reaches the day buckets
    st2 = SeriesState()
    feed(seasonal, st2, data)
    feed(seasonal, st2, [20.0] * 20)  # walk through the night buckets
    assert not feed(seasonal, st2, [60.0])[-1].breaching


def test_seasonal_fallback_to_global_until_a_bucket_is_ready() -> None:
    cfg = ewma_cfg(seasonality=seasonality(min_bucket_samples=1000))
    st = SeriesState()
    feed(cfg, st, [30.0] * 20)
    mean = st.main.mean
    v = feed(cfg, st, [31.0])[-1]
    assert v.baseline == pytest.approx(mean)  # global baseline used


def test_state_survives_json_roundtrip_mid_stream() -> None:
    cfg = ewma_cfg(seasonality=seasonality(), warmup_samples=100)
    data = _day_night(8, seed=9)
    a, b = SeriesState(), SeriesState()
    feed(cfg, a, data[:200])
    # persist -> reload (what detector_state does): main row + bucket rows
    main = json.loads(json.dumps(a.main_json()))
    buckets = {k: json.loads(json.dumps(v.to_json())) for k, v in a.buckets.items()}
    b = SeriesState.from_rows(main, buckets)
    va = feed(cfg, a, data[200:])
    vb = feed(cfg, b, data[200:])
    assert [(v.breaching, round(v.baseline, 9), round(v.threshold, 9)) for v in va] == [
        (v.breaching, round(v.baseline, 9), round(v.threshold, 9)) for v in vb
    ]
    assert math.isclose(a.main.mean, b.main.mean)


def test_non_finite_samples_are_ignored() -> None:
    cfg = ewma_cfg()
    st = SeriesState()
    feed(cfg, st, [20.0] * 5)
    n = st.main.n
    for bad in (float("nan"), float("inf")):
        t = st.last_ts + timedelta(seconds=15)  # type: ignore[operator]
        assert step(cfg, st, t, bad, alert_firing=False, max_gap=GAP, max_freeze=MAX_FREEZE) is None
    assert st.main.n == n and math.isfinite(st.main.mean)
