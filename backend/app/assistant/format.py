"""Compact tool results (ADR 0011 s.4): short keys, times to the second, no unneeded fields, and a
hard token budget for ALL tool results of one question. Truncation is by whole rows and says so.

Token counts come from a `TokenCounter`. In production it is llama-server's /tokenize (exact). The
fallback `utf8_bytes` is a strict UPPER bound for the byte-level BPE tokenizers we serve (every
token covers at least one byte), so a block that fits by bytes always fits by tokens.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

TokenCounter = Callable[[str], Awaitable[int]]


async def utf8_bytes(text: str) -> int:
    return len(text.encode())


def data_block(block_id: str, body: str) -> str:
    """Untrusted data wrapper (ADR 0011 s.8): nothing inside can close it or open a fake block."""
    safe = body.replace("<", "‹").replace(">", "›")
    return f'<data id="{block_id}">\n{safe}\n</data>'


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


TimeFmt = str  # strftime pattern shared by all rows of one block


def ts(dt: datetime | None, *, fmt: TimeFmt) -> str | None:
    """UTC to the second; the part common to all rows of a block lives in its header."""
    return None if dt is None else dt.strftime(fmt)


def num(v: float | None) -> float | int | None:
    if v is None:
        return None
    r = round(float(v), 1)
    return int(r) if r.is_integer() else r


def time_context(times: list[datetime | None]) -> tuple[TimeFmt, dict[str, Any]]:
    """(row time format, header fields). Digits are expensive for the tokenizer (each one is a
    token), so a date shared by every row is written once, in the header."""
    known = [t for t in times if t is not None]
    if known and len({t.date() for t in known}) == 1:
        return "%H:%M:%S", {"vaqt": "UTC", "sana": known[0].strftime("%Y-%m-%d")}
    if len({t.year for t in known}) <= 1:
        return "%m-%d %H:%M:%S", {"vaqt": "UTC", **({"yil": known[0].year} if known else {})}
    return "%Y-%m-%d %H:%M:%S", {"vaqt": "UTC"}


@dataclass
class Block:
    block_id: str
    text: str
    tokens: int
    rows_total: int
    rows_shown: int
    excerpt: bool = False

    @property
    def truncated(self) -> bool:
        return self.rows_shown < self.rows_total


def truncation_note(total: int, shown: int) -> str:
    return f"{total} ta qatordan {shown} tasi ko'rsatildi"


async def render_block(
    block_id: str,
    header: dict[str, Any],
    rows: list[str],
    budget: int,
    count: TokenCounter,
    total: int | None = None,
) -> Block | None:
    """The largest prefix of `rows` whose WHOLE block (wrapper included) fits `budget` tokens.
    None when not even the header fits (the caller stops calling tools then)."""
    total = max(len(rows), total or 0)  # the query may have capped what it fetched

    def build(shown: int) -> str:
        lines = [dumps({**header, "qatorlar": total, "korsatildi": shown})]
        lines += rows[:shown]
        if shown < total:
            lines.append(truncation_note(total, shown))
        return data_block(block_id, "\n".join(lines))

    sizes: dict[int, int] = {}

    async def size(shown: int) -> int:
        if shown not in sizes:
            sizes[shown] = await count(build(shown))
        return sizes[shown]

    if await size(0) > budget:
        return None
    lo, hi = 0, len(rows)  # invariant: size(lo) fits
    if await size(hi) <= budget:
        lo = hi
    while lo < hi - 1:
        mid = (lo + hi) // 2
        if await size(mid) <= budget:
            lo = mid
        else:
            hi = mid
    return Block(block_id, build(lo), await size(lo), total, lo)


async def render_excerpt(
    block_id: str,
    header: dict[str, Any],
    body: str,
    make_row: Callable[[str], str],
    budget: int,
    count: TokenCounter,
    total: int = 1,
) -> tuple[Block | None, str]:
    """Preserve the source and a nonempty excerpt if a whole note cannot fit."""
    block = await render_block(block_id, header, [make_row(body)], budget, count, total=total)
    if block and block.rows_shown:
        return block, body
    header = {**header, "matn_qisqartirildi": True}
    lo, hi = 1, len(body) - 1
    best: tuple[Block | None, str] = (None, "")
    while lo <= hi:
        mid = (lo + hi) // 2
        excerpt = body[:mid].rstrip() + "…"
        block = await render_block(
            block_id, header, [make_row(excerpt)], budget, count, total=total
        )
        if block and block.rows_shown:
            block.excerpt = True
            best = block, excerpt
            lo = mid + 1
        else:
            hi = mid - 1
    return best
