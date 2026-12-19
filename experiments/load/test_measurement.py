"""Protect the stop threshold, the agent wire format and the lost-point denominator."""

from datetime import UTC, datetime

import pytest
from app.schemas.ingest import IngestRequest
from measure import stop_reason
from observer.wire import valid_ack
from simulator import samples


def test_stop_only_above_one_percent_of_completed_attempts():
    hundred = [(True, 1)] * 99 + [(False, 1)]
    assert stop_reason(2048, [], hundred, []) is None
    assert stop_reason(2048, [], hundred[1:], []) == "ingest errors > 1%"
    assert stop_reason(2048, [], [], hundred[1:]) == "dashboard errors > 1%"


def test_memory_headroom_stops_ramp_before_exhaustion():
    assert stop_reason(511, [], [], []) == "WSL MemAvailable < 512 MiB"
    stats = [{"services": {"db": {"ram_mib": 96, "ram_limit_mib": 100}}}]
    assert stop_reason(2048, stats, [], []) == "container memory > 95% of limit"


@pytest.mark.parametrize(
    "counts, ok",
    [
        ((12, 1, 0), True),
        ((13, 0, 0), True),
        ((12, 0, 1), False),
        ((12, True, 0), False),
        ((12, 0, 0), False),
        ((14, -1, 0), False),
    ],
)
def test_acknowledgment_requires_every_point(counts, ok):
    data = dict(zip(("accepted", "duplicates", "rejected"), counts, strict=True))
    assert valid_ack(data, 13) is ok


def test_virtual_batch_has_thirteen_unique_agent_keys():
    stamp = datetime.now(UTC).isoformat()
    body = IngestRequest(
        hostname="sim-001",
        agent_version="test",
        sent_at=stamp,
        samples=samples(1, 17, stamp),
    )
    assert (
        len({(p.ts, p.metric, p.label) for p in body.samples})
        == len(body.samples)
        == 13
    )
