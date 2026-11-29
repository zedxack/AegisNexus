import random
from datetime import UTC, datetime

from aegis_agent.collector import Sample
from aegis_agent.sender import MAX_SAMPLES_PER_REQUEST, SampleBuffer, backoff_delay


def samples(n: int) -> list[Sample]:
    ts = datetime.now(UTC)
    return [Sample(ts, "cpu.percent", f"l{i}", 1.0) for i in range(n)]


def test_buffer_expires_batches_older_than_max_age() -> None:
    clock = {"t": 0.0}
    buf = SampleBuffer(max_age_seconds=3600, clock=lambda: clock["t"])
    buf.add(samples(2))
    clock["t"] = 1800
    buf.add(samples(3))
    assert len(buf) == 2
    clock["t"] = 3601  # first batch is now > 1 h old
    n, chunk = buf.peek_chunk()
    assert (n, len(chunk)) == (1, 3)
    assert buf.expired == 2


def test_chunking_respects_backend_limit() -> None:
    buf = SampleBuffer()
    for _ in range(5):
        buf.add(samples(400))
    n, chunk = buf.peek_chunk()
    assert n == 2 and len(chunk) == 800 <= MAX_SAMPLES_PER_REQUEST
    buf.drop(n)
    assert len(buf) == 3


def test_backoff_grows_is_capped_and_jittered() -> None:
    rng = random.Random(1)
    delays = [backoff_delay(n, rng=rng) for n in range(1, 12)]
    assert 0.5 <= delays[0] <= 1.0
    assert 30 <= delays[-1] <= 60  # capped at 60 s
    for n in range(1, 8):
        d = min(60, 2 ** (n - 1))
        assert d / 2 <= backoff_delay(n, rng=rng) <= d
    assert len({backoff_delay(5, rng=rng) for _ in range(20)}) > 1  # jitter
