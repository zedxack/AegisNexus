"""Streaming equivalent of window.trailing_run (pure).

Same semantics as the static rules: a state (breaching / clear) must persist for
``for_seconds`` (first ts -> last ts) before it counts; a gap > max_gap restarts the run, so
nothing fires "across" a hole in the data; a flip restarts the run.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class RunTracker:
    breaching: bool = False
    start: datetime | None = None
    last: datetime | None = None

    def observe(self, ts: datetime, breaching: bool, max_gap: float) -> None:
        if (
            self.start is None
            or self.last is None
            or breaching != self.breaching
            or (ts - self.last).total_seconds() > max_gap
        ):
            self.breaching, self.start = breaching, ts
        self.last = ts

    @property
    def span_seconds(self) -> float:
        if self.start is None or self.last is None:
            return 0.0
        return (self.last - self.start).total_seconds()

    def fires(self, for_seconds: float, tolerance: float = 0.0) -> bool:
        return (
            self.breaching
            and self.start is not None
            and self.span_seconds >= for_seconds - tolerance
        )

    def clears(self, clear_for_seconds: float, tolerance: float = 0.0) -> bool:
        return (
            not self.breaching
            and self.start is not None
            and self.span_seconds >= clear_for_seconds - tolerance
        )

    def fresh(self, now: datetime, max_gap: float) -> bool:
        """False when the newest sample is stale (agent silent): say nothing, like static rules."""
        return self.last is not None and (now - self.last).total_seconds() <= max_gap

    def to_json(self) -> dict[str, Any]:
        return {
            "breaching": self.breaching,
            "start": self.start.isoformat() if self.start else None,
            "last": self.last.isoformat() if self.last else None,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "RunTracker":
        return cls(
            bool(d["breaching"]),
            datetime.fromisoformat(d["start"]) if d["start"] else None,
            datetime.fromisoformat(d["last"]) if d["last"] else None,
        )
