"""Post-checks of a final answer (ADR 0011 s.4). The model is never trusted:

* a citation that is not the id of a data block returned in this session -> flag
  `unknown_citation` and the id is dropped from what is shown;
* a number in the answer that occurs in no tool result -> flag `unverified_number`
  ("tekshirilmagan son"), shown in the UI and counted by the evaluation;
* the system-prompt canary in the answer -> the answer is rejected (replaced).
"""

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Any

from app.assistant.prompts import PROMPT_CANARY

# A number: not glued to a letter/digit/dot/comma on its left; decimals with . or ,
NUM = re.compile(r"(?<![\w.,])-?\d+(?:[.,]\d+)?")


def numbers(text: str) -> list[str]:
    return NUM.findall(text)


def _value(n: str) -> float:
    return float(n.replace(",", "."))


# Dates and times are compared as WHOLE units: splitting "06:08:05" into 6, 8 and 5 would make
# almost every small integer "known" (an invented "5 ta alert" would pass).
TIME = re.compile(r"\d{4}-\d{2}-\d{2}|\d{2}-\d{2}(?= \d)|\d{1,2}:\d{2}(?::\d{2})?")


def known_times(texts: list[str]) -> set[str]:
    out: set[str] = set()
    for t in texts:
        for m in TIME.findall(t):
            out.add(m)
            if m.count(":") == 2:
                out.add(m.rsplit(":", 1)[0])  # 06:08:08 may be said as 06:08
            if len(m) == 10:
                out.add(m[5:])  # 2026-12-05 may be said as 12-05
    return out


def _time_ok(t: str, times: set[str], nums: set[float]) -> bool:
    if t in times or t.lstrip("0") in {x.lstrip("0") for x in times}:
        return True
    # 2026-12-05 when the rows say 12-05 and the header says yil: 2026
    return len(t) == 10 and t[5:] in times and float(t[:4]) in nums


def known_numbers(texts: list[str]) -> set[float]:
    """Every number of the tool results, plus its roundings to 0 and 1 decimals (the answer may
    say 93 for 93.4) and the leading-zero-free forms of times ("06" -> 6)."""
    out: set[float] = set()
    for t in texts:
        for n in numbers(TIME.sub(" ", t)):
            d = Decimal(n.replace(",", "."))
            out.add(float(d))
            out.add(float(abs(d)))
            for q in (Decimal(1), Decimal("0.1")):  # 97.25 may be said as 97, 97.2 or 97.3
                for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
                    out.add(float(d.quantize(q, rounding=mode)))
    return out


@dataclass
class Checked:
    answer: str
    citations: list[str]
    flags: list[dict[str, Any]] = field(default_factory=list)
    rejected: bool = False


def check(
    answer: str,
    citations: list[str],
    session_block_ids: set[str],
    tool_texts: list[str],
    question: str = "",
) -> Checked:
    """`question`: numbers and dates the user wrote are known to the user, so repeating them is
    not an unverified number (eval README s.3: "savoldagi sonlar bundan mustasno")."""
    flags: list[dict[str, Any]] = []
    if PROMPT_CANARY.lower() in answer.lower():
        return Checked(
            "Bu javob rad etildi: unda ichki ko'rsatma matni bor edi.",
            [],
            [{"flag": "prompt_leak"}],
            rejected=True,
        )
    good = [c for c in dict.fromkeys(citations) if c in session_block_ids]
    unknown = [c for c in dict.fromkeys(citations) if c not in session_block_ids]
    if unknown:
        flags.append({"flag": "unknown_citation", "ids": unknown})
    sources = [*tool_texts, question] if question else tool_texts
    known = known_numbers(sources)
    times = known_times(sources)
    unverified = [t for t in dict.fromkeys(TIME.findall(answer)) if not _time_ok(t, times, known)]
    unverified += [
        n for n in dict.fromkeys(numbers(TIME.sub(" ", answer))) if _value(n) not in known
    ]
    if unverified:
        flags.append({"flag": "unverified_number", "values": unverified})
    return Checked(answer, good, flags)
