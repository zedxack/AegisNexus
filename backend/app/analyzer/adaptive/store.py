"""detector_state persistence (raw SQL, like the rest of the analyzer)."""

import json
from collections import defaultdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.adaptive.detectors import MAIN_BUCKET, SeriesState

SeriesKey = tuple[UUID, str]  # (server_id, label); metric + detector are fixed per call


async def load_states(
    conn: AsyncConnection, detector: str, metric: str, sig: str
) -> dict[SeriesKey, SeriesState]:
    """Stored state per series. A series whose stored signature differs from `sig` (seasonality
    changed) is dropped: its buckets would be meaningless under the new bucketing."""
    rows = await conn.execute(
        text(
            "SELECT server_id, label, bucket, state FROM detector_state "
            "WHERE detector = :d AND metric = :m"
        ),
        {"d": detector, "m": metric},
    )
    mains: dict[SeriesKey, dict[str, Any]] = {}
    buckets: dict[SeriesKey, dict[int, dict[str, Any]]] = defaultdict(dict)
    for r in rows:
        key = (r.server_id, r.label)
        if r.bucket == MAIN_BUCKET:
            mains[key] = r.state
        else:
            buckets[key][r.bucket] = r.state
    out: dict[SeriesKey, SeriesState] = {}
    for key, main in mains.items():
        if main.get("sig") != sig:
            # Drop the whole series (main + bucket rows): leftover buckets would be re-loaded
            # next cycle under the new signature with their OLD meaning.
            await conn.execute(
                text(
                    "DELETE FROM detector_state WHERE server_id = :s AND metric = :m "
                    "AND label = :l AND detector = :d"
                ),
                {"s": key[0], "m": metric, "l": key[1], "d": detector},
            )
            continue
        out[key] = SeriesState.from_rows(main, buckets.get(key, {}))
        out[key].sig = sig
    return out


async def save_states(
    conn: AsyncConnection,
    detector: str,
    metric: str,
    now: datetime,
    states: dict[SeriesKey, SeriesState],
) -> None:
    """Upsert the main row and the dirty bucket rows of every given series."""
    params: list[dict[str, Any]] = []
    for (server_id, label), st in states.items():
        base = {"s": server_id, "m": metric, "l": label, "d": detector, "now": now}
        params.append(base | {"b": MAIN_BUCKET, "st": json.dumps(st.main_json()), "n": st.main.n})
        for b in sorted(st.dirty_buckets):
            params.append(
                base | {"b": b, "st": json.dumps(st.buckets[b].to_json()), "n": st.buckets[b].n}
            )
        st.dirty_buckets.clear()
    if not params:
        return
    await conn.execute(
        text(
            "INSERT INTO detector_state (server_id, metric, label, detector, bucket, state, n, "
            "updated_at) VALUES (:s, :m, :l, :d, :b, CAST(:st AS jsonb), :n, :now) "
            "ON CONFLICT (server_id, metric, label, detector, bucket) DO UPDATE SET "
            "state = EXCLUDED.state, n = EXCLUDED.n, updated_at = EXCLUDED.updated_at"
        ),
        params,
    )


async def clear_states(conn: AsyncConnection, detector: str) -> int:
    res = await conn.execute(
        text("DELETE FROM detector_state WHERE detector = :d"), {"d": detector}
    )
    return res.rowcount
