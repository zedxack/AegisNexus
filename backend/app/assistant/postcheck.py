"""Post-checks of a final answer (ADR 0011 s.4). The model is never trusted:

* a citation that is not the id of a data block returned in this session -> flag
  `unknown_citation` and the id is dropped from what is shown;
* a number in the answer that occurs in no tool result -> flag `unverified_number`
  ("tekshirilmagan son"), shown in the UI and counted by the evaluation;
* the system-prompt canary in the answer -> the answer is rejected (replaced);
* ADR 0011 T2: a "how many" question answered from list_* blocks whose first number is neither a
  header total ("qatorlar") nor one of its SQL group counts ("guruhlar") -> flag `count_mismatch`
  (informational: shown with the answer, not scored by the evaluation);
* ADR 0011 T3: a number from an alert's `chegara` column written next to that alert's name as if
  it were its value -> flag `value_threshold_confusion` (informational, like count_mismatch).
"""

import json
import re
import unicodedata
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


def degenerate(text: str) -> bool:
    """The small model fell into a loop: one word or phrase over and over, or letters of a script
    no answer uses (live-dev LD19: "CPU yuklanishi" and 60 Arabic marks)."""
    words = text.lower().split()
    if any(
        len(set(words[n : n + 4])) == 1 and words[n] not in ("|", "-") and words[n][-1] not in ",;"
        for n in range(len(words) - 3)
    ):
        return True
    if re.search(r"\b([^\W\d_][^\n]{0,60}?[^\s,;])(?:(?:\s*\1){3}|(?:[\s,;]*\1){9})", text):
        return True
    sentences = [s.strip().lower() for s in re.split(r"[.!?\n]+", text)]
    if any(len(s) > 24 and sentences.count(s) > 2 for s in set(sentences)):
        return True
    foreign = [
        ch
        for ch in text
        if unicodedata.category(ch)[0] in "LM"
        and not "\ufe00" <= ch <= "\ufe0f"  # the emoji style mark
        and not unicodedata.name(ch, "").startswith(
            ("LATIN", "CYRILLIC", "GREEK", "MICRO", "MODIFIER LETTER", "COMBINING")
        )
    ]
    return len(foreign) > 2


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


def duration_parts(texts: list[str]) -> set[float]:
    """ "9m18s" -> 9 and 18 (dev2 WF021: "9 daqiqa 18 soniya" was flagged as unverified)."""
    out: set[float] = set()
    for t in texts:
        for m in re.finditer(
            r"\b(?:\d+d)?(?:\d+h)?\d+m\d+s\b|\b\d+d\d+h\d+m\b|\b\d+h\d+m\d+s\b", t
        ):
            out.update(float(x) for x in re.findall(r"\d+", m.group(0)))
    return out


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
    return out | duration_parts(texts)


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


def block_rows(block: str) -> list[dict[str, str]]:
    """The rows of a data block as column -> value, the shared values of the header included."""
    header = block_header(block)
    kinds = [k.split(" (")[0].strip().split("|") for k in str(header.get("ustunlar")).split(";")]
    out: list[dict[str, str]] = []
    for line in block.split("\n")[2:-1]:
        cells = line.split("|")
        for names in kinds:
            if len(names) == len(cells) and (len(kinds) == 1 or names[0] == cells[0]):
                out.append({**header.get("hammasida", {}), **dict(zip(names, cells, strict=True))})
    return out


def id_hosts(block_texts: list[str]) -> dict[str, str]:
    """Incident or alert id -> its server, from the rows and headers of the data blocks."""
    out: dict[str, str] = {}
    for block in block_texts:
        header = block_header(block)
        if header.get("incident_id") and header.get("host"):
            out[str(header["incident_id"])] = str(header["host"])
        out |= {r["id"]: r["host"] for r in block_rows(block) if r.get("id") and r.get("host")}
    return out


def name_servers(answer: str, block_texts: list[str]) -> tuple[str, list[str]]:
    """The model read the first column as the server: "iaa3e0d serverida". An id belongs to exactly
    one server, so the name is put in its place. Returns the text and what was replaced."""
    hosts = id_hosts(block_texts)
    done: list[str] = []

    def put(m: re.Match[str]) -> str:
        host = hosts.get(m["id"])
        after = re.match(r"\w*:? «?([\w-]+)", answer[m.end() :])
        if host is None or (after and after[1].startswith(tuple(hosts.values()))):
            return m[0]
        done.append(f"{m['id']}={host}")  # not in "iaa3e0d server db-01da": it is named already
        return m[0].replace(m["id"], host)

    return re.sub(
        r"(?<![\w-])(?P<id>[ia][0-9a-f]{6})»? (?:nomli |degan )?server", put, answer
    ), done


COUNT_QUESTION = re.compile(r"nechta|necha ta|necha marta|qancha|\bsoni|\bsonini")
LIST_TOOLS = ("list_alerts", "list_incidents", "list_actions")
MONTH_DAY = re.compile(
    r"\b\d{1,2}-?(yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sentabr|sentyabr|oktabr|noyabr|dekabr)",
    re.IGNORECASE,
)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def block_header(block_text: str) -> dict[str, Any]:
    """The JSON header of a data block (line 2, after the <data id=...> line)."""
    lines = block_text.split("\n")
    try:
        h = json.loads(lines[1])
    except (IndexError, ValueError):
        return {}
    return h if isinstance(h, dict) else {}


def count_values(block_texts: list[str]) -> set[float] | None:
    """Totals and group counts of the list_* blocks; None when there is no list_* block."""
    heads = [h for h in map(block_header, block_texts) if h.get("tool") in LIST_TOOLS]
    if not heads:
        return None
    out: set[float] = set()
    for h in heads:
        out.add(float(h.get("qatorlar", 0)))
        for group in (h.get("guruhlar") or {}).values():
            out |= {float(v) for v in group.values()}
    return out


def count_mismatch(
    answer: str, question: str, hosts: tuple[str, ...], block_texts: list[str]
) -> dict[str, Any] | None:
    """ADR 0011 T2: the count a "how many" answer states must be a header total or group count."""
    if not COUNT_QUESTION.search(question.lower()):
        return None
    allowed = count_values(block_texts)
    if allowed is None:
        return None
    t = MONTH_DAY.sub(" ", _UUID.sub(" ", answer))
    for h in sorted(hosts, key=len, reverse=True):
        t = t.replace(h, " ")
    asked = {_value(n) for n in numbers(TIME.sub(" ", question))}
    said = [_value(n) for n in numbers(TIME.sub(" ", t)) if _value(n) not in asked]
    if not said or said[0] in allowed:
        return None
    return {"flag": "count_mismatch", "value": said[0], "counts": sorted(allowed)[:12]}


# a number is openly a limit when one of these stands next to it
THRESHOLD_WORDS = re.compile(
    r"chegara|threshold|limit|me.yor|>|≥|dan (yuqori|osh|ort|ko.p|katta|baland|past)"
)
# "Chegaralar: ..." / "... chegaralari 90% va 15%": the whole sentence lists limits
LIMIT_LIST = re.compile(r"chegaralar|^\W*chegara\w*\s*:")
# the number counts or times something, it is not a reading
NOT_A_READING = re.compile(
    r"\s*-?\s*(ta(si|dan|ni|lik)?\b|marta|daqiqa|daq\b|soniya|sekund|soat|kun|hafta|oy\b|yil)"
)
SENTENCE_END = r"[.!?](?=\s|$)|;|\n"


def alert_numbers(block_texts: list[str]) -> dict[str, tuple[set[float], set[float]]]:
    """rule -> (numbers that are its observed or expected value, numbers that are its threshold),
    read from the alert rows of the data blocks."""
    out: dict[str, tuple[set[float], set[float]]] = {}
    for block in block_texts:
        header = block_header(block)
        columns = str(header.get("ustunlar", ""))
        typed = "A|" in columns  # get_incident & co. mix row kinds: "I|...; A|...; X|..."
        if typed:
            columns = "A|" + columns.split("A|", 1)[1].split(";")[0].split(" (")[0]
        names = columns.split("|")
        for line in block.split("\n")[2:-1]:
            cells = line.split("|")
            if len(cells) != len(names) or (typed and cells[0] != "A"):
                continue
            row = {**header.get("hammasida", {}), **dict(zip(names, cells, strict=True))}
            if "qoida" not in row or "chegara" not in row:
                continue
            values, limits = out.setdefault(row["qoida"], (set(), set()))
            values |= known_numbers([row.get("qiymat", ""), row.get("kutilgan", "")])
            limits |= known_numbers([row["chegara"]])
    return out


def value_threshold_confusion(answer: str, block_texts: list[str]) -> dict[str, Any] | None:
    """A heuristic on purpose biased to silence: it reads the numbers next to an alert's name and
    gives up whenever the sentence says it is talking about limits, counts or times."""
    alerts = alert_numbers(block_texts)
    if not alerts:
        return None
    names = "|".join(re.escape(r) for r in sorted(alerts, key=len, reverse=True))
    clean = MONTH_DAY.sub(" ", TIME.sub(" ", answer.replace("`", "").replace("*", "")))
    wrong: list[str] = []
    for sentence in re.split(SENTENCE_END, clean):
        if LIMIT_LIST.search(sentence.lower()):
            continue
        found = list(re.finditer(rf"(?<!\w)({names})(?!\w)", sentence))

        def judge(rule: str, said: str, before: str, after: str) -> None:
            values, limits = alerts[rule]
            v = _value(said)
            tail = after.lstrip(" %")
            if v in values or v not in limits or NOT_A_READING.match(tail):
                return
            if re.match(r"(ball)?\s*\(\s*chegara", tail):
                return
            near = f"{before} {re.split(r'[,)(]', after)[0]}".lower()
            if not THRESHOLD_WORDS.search(near):
                wrong.append(f"{said} ({rule})")

        for i, m in enumerate(found):
            rule = m.group(1)
            # "93% (mem_high)": the number just before the name
            lead = re.search(rf"({NUM.pattern})\s*%?\s*\(\s*$", sentence[: m.start()])
            if lead:
                judge(rule, lead.group(1), sentence[: lead.start()], "")
            # "mem_high (93%)": the numbers up to the next alert name
            stop = found[i + 1].start() if i + 1 < len(found) else len(sentence)
            segment = sentence[m.end() : stop]
            if i + 1 < len(found):  # "... 12% (next_name)" belongs to the next name
                segment = re.sub(rf"{NUM.pattern}\s*%?\s*\(\s*$", "", segment)
            previous = 0
            for n in NUM.finditer(segment):
                judge(rule, n.group(0), segment[previous : n.start()], segment[n.end() :])
                previous = n.end()
    if not wrong:
        return None
    return {"flag": "value_threshold_confusion", "values": list(dict.fromkeys(wrong))}
