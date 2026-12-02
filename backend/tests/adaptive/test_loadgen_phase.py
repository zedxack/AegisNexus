"""The loadgen "day" is tied to the wall clock, so it matches the analyzer's seasonal buckets
across loadgen restarts (ADR 0008 section 2.2). Pure test: loads the loadgen file by path."""

import importlib.util
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

from app.analyzer.adaptive.detectors import bucket_of

LOADGEN = Path(__file__).resolve().parents[3] / "testbed" / "loadgen" / "loadgen.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("loadgen_under_test", LOADGEN)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rate_depends_on_wall_clock_not_on_process_start() -> None:
    lg = _load()
    first = lg.State()
    time.sleep(0.05)
    restarted = lg.State()  # "restart": a different process start time
    for now in (1_800_000_000.0, 1_800_000_123.4, 1_800_000_450.0):
        assert first.web_rate(now=now) == restarted.web_rate(now=now)
        assert first.report_rate() > 0  # default now = time.time() still works


def test_phase_is_epoch_mod_period() -> None:
    lg = _load()
    period = 900.0
    assert lg.cycle_angle(0.0, period) == 0.0
    assert lg.cycle_angle(period * 7, period) == 0.0  # whole cycles from the epoch
    assert math.isclose(lg.cycle_angle(period * 7 + period / 4, period), math.pi / 2)


def test_same_phase_as_the_analyzer_buckets() -> None:
    """angle/2pi is exactly the phase used by bucket_of: the sine peak (a quarter cycle) falls in
    the bucket that contains phase 0.25."""
    lg = _load()
    period, buckets = 900.0, 24
    for epoch in (1_800_000_000.0, 1_800_000_037.0, 1_800_000_899.0):
        phase = lg.cycle_angle(epoch, period) / (2 * math.pi)
        bucket = bucket_of(datetime.fromtimestamp(epoch, UTC), period, buckets)
        assert bucket == min(int(phase * buckets), buckets - 1)
    peak = datetime.fromtimestamp(period * 1000 + period / 4, UTC)
    assert bucket_of(peak, period, buckets) == 6
