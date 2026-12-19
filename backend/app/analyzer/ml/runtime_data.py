"""Metric queries and evidence look-back used by the live statistical detectors."""

import math
from collections import defaultdict
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

SAMPLE_INTERVAL = 15.0  # agent report interval; only used to size the look-back


async def fetch_series(
    conn: AsyncConnection, metrics: set[str] | frozenset[str], since: datetime
) -> tuple[
    dict[UUID, tuple[str, str]], dict[UUID, dict[tuple[str, str], list[tuple[datetime, float]]]]
]:
    """({server_id: (hostname, status)}, {server_id: {(metric, label): [(ts, value)]}})."""
    rows = await conn.execute(
        text(
            "SELECT m.server_id, s.hostname, s.status, m.metric, m.label, m.ts, m.value "
            "FROM metric_samples m JOIN servers s ON s.id = m.server_id "
            "WHERE s.is_active AND m.metric = ANY(:metrics) AND m.ts >= :since "
            "ORDER BY m.server_id, m.metric, m.label, m.ts"
        ),
        {"metrics": sorted(metrics), "since": since},
    )
    meta: dict[UUID, tuple[str, str]] = {}
    data: dict[UUID, dict[tuple[str, str], list[tuple[datetime, float]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for r in rows:
        meta[r.server_id] = (r.hostname, r.status)
        data[r.server_id][(r.metric, r.label)].append((r.ts, r.value))
    return meta, data


def evidence_tail(cfg_for: int, cfg_clear: int, gap: float) -> int:
    """How many trailing evidence points a decision may need."""
    return math.ceil((max(cfg_for, cfg_clear) + 2 * gap) / SAMPLE_INTERVAL) + 2
