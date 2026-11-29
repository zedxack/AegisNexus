"""Sustained-breach logic over one time series (pure functions, no I/O).

A series is a list of (ts, value) sorted ascending. Looking backwards from the newest sample we
find the *trailing run*: consecutive samples that are all in the same state (breaching / not
breaching) and are never more than ``max_gap`` seconds apart. The run is only trusted when the
newest sample is fresh (``now - ts <= max_gap``), otherwise the verdict is "stale" (unknown).

    fire    <=> trailing run is breaching and spans >= for_seconds   (first ts -> last ts)
    resolve <=> trailing run is clear     and spans >= clear_for_seconds

Consequences: a single spike never fires (run too short), a gap in the data restarts the run
(no firing "across" a hole), and missing data never resolves anything.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Run:
    breaching: bool
    start: datetime  # ts of the first sample of the trailing run
    end: datetime  # ts of the newest sample
    last_value: float
    samples: int

    @property
    def span_seconds(self) -> float:
        return (self.end - self.start).total_seconds()


def trailing_run(
    series: Sequence[tuple[datetime, float]],
    breaches: Callable[[float], bool],
    now: datetime,
    max_gap: float,
) -> Run | None:
    """The trailing run of equal breach-state, or None when there is no fresh data."""
    if not series:
        return None
    end, last_value = series[-1]
    if (now - end).total_seconds() > max_gap:
        return None  # stale: the agent stopped reporting; say nothing
    state = breaches(last_value)
    start = end
    count = 1
    for i in range(len(series) - 2, -1, -1):
        ts, value = series[i]
        if breaches(value) != state or (start - ts).total_seconds() > max_gap:
            break
        start = ts
        count += 1
    return Run(state, start, end, last_value, count)


# Sample timestamps are taken when the agent starts collecting, so consecutive samples are
# 15 s +- a fraction of a second apart: "3 samples = 30 s" can measure 29.6 s. Without a small
# tolerance a 30 s rule would randomly wait for a 4th sample (+15 s). 2 s is far below one sample
# interval, so it never lets a run with a missing sample count as long enough.
DEFAULT_TOLERANCE = 2.0


def should_fire(run: Run | None, for_seconds: float, tolerance: float = 0.0) -> bool:
    return run is not None and run.breaching and run.span_seconds >= for_seconds - tolerance


def should_resolve(run: Run | None, clear_for_seconds: float, tolerance: float = 0.0) -> bool:
    return (
        run is not None and not run.breaching and run.span_seconds >= clear_for_seconds - tolerance
    )
