"""The ingest acknowledgment contract used by the real sender (no HTTP dependencies)."""


def valid_ack(data, batch_size):
    if not isinstance(data, dict):
        return False
    counts = [data.get(k) for k in ("accepted", "duplicates", "rejected")]
    return all(type(n) is int and n >= 0 for n in counts) and (
        counts[2] == 0 and sum(counts) == batch_size
    )
