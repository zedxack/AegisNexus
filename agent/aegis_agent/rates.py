class RateTracker:
    """Turns monotonically increasing counters into per-second rates."""

    def __init__(self) -> None:
        self._prev: dict[str, tuple[float, float]] = {}

    def update(self, key: str, counter: float, now: float) -> float | None:
        """Return the rate since the previous call for ``key``.

        ``None`` on the first observation, when time did not advance, or when the counter went
        backwards (reset/wrap) - in the last case the new value becomes the baseline.
        """
        prev = self._prev.get(key)
        self._prev[key] = (counter, now)
        if prev is None:
            return None
        prev_counter, prev_now = prev
        dt = now - prev_now
        if dt <= 0 or counter < prev_counter:
            return None
        return (counter - prev_counter) / dt
