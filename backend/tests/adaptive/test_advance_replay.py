"""advance() is the single fire/resolve decision shared by the live runner and the replay."""

from datetime import timedelta

from app.analyzer.adaptive.detectors import Act, SeriesState, advance
from app.analyzer.adaptive.replay import replay_series

from .helpers import GAP, MAX_FREEZE, STEP, T0, ewma_cfg


def _adv(cfg, st, i, x, **kw):  # type: ignore[no-untyped-def]
    args = dict(alerting=False, maintenance=False, historic=False, max_gap=GAP,
                max_freeze=MAX_FREEZE, tolerance=0.0)  # fmt: skip
    return advance(cfg, st, T0 + timedelta(seconds=STEP * i), x, **(args | kw))


def test_historic_and_maintenance_samples_never_fire() -> None:
    cfg = ewma_cfg(warmup_samples=10, for_seconds=30, min_sigma=1.0)
    for kw in ({"historic": True}, {"maintenance": True}):
        st = SeriesState()
        acts = [_adv(cfg, st, i, 10.0 + (i % 2) * 0.1, **kw)[1] for i in range(20)]
        acts += [_adv(cfg, st, 20 + i, 90.0, **kw)[1] for i in range(10)]
        assert set(acts) == {Act.NONE}, kw


def test_fire_then_resolve_and_duplicate_sample_is_ignored() -> None:
    cfg = ewma_cfg(warmup_samples=10, for_seconds=30, clear_for_seconds=30, min_sigma=1.0)
    st = SeriesState()
    for i in range(20):
        _adv(cfg, st, i, 10.0 + (i % 2) * 0.1)
    acts = []
    alerting = False
    for i in range(20, 32):
        _, a = _adv(cfg, st, i, 90.0, alerting=alerting)
        alerting = alerting or a is Act.FIRE
        acts.append(a)
    assert acts.count(Act.FIRE) >= 1
    assert _adv(cfg, st, 31, 90.0, alerting=True) == (None, Act.NONE)  # same ts again
    resolved = False
    for i in range(32, 45):
        _, a = _adv(cfg, st, i, 10.0, alerting=True)
        resolved = resolved or a is Act.RESOLVE
    assert resolved


def test_replay_series_pairs_each_fire_with_its_resolve() -> None:
    cfg = ewma_cfg(warmup_samples=10, for_seconds=30, clear_for_seconds=30, min_sigma=1.0)
    xs = [10.0 + (i % 2) * 0.1 for i in range(20)] + [90.0] * 10 + [10.0] * 12
    samples = [(T0 + timedelta(seconds=STEP * i), x) for i, x in enumerate(xs)]
    alerts = replay_series(cfg, "h", "", samples, max_gap=GAP, max_freeze=MAX_FREEZE, tolerance=0.0)
    assert len(alerts) == 1
    a = alerts[0]
    assert a.started_at >= samples[20][0] and a.resolved_at is not None
    assert a.resolved_at > a.started_at
