"""An answer must not deny what was just read. The 4B model saw two firing alerts that began weeks
ago and wrote "hozirgi vaqt uchun yonib turgan xabarlar topilmadi" (chat-dev2). Code compares such
a sentence with the rows of the data blocks and puts the rows in its place.

Only a clause of nothing but known words counts: "printer uchun yonib turgan xabar topilmadi" may
well be true next to a firing CPU alert, and a list of all such words would never be complete."""

import re

from app.assistant import grounding, postcheck
from app.assistant.guard import normalise

_DENIED = re.compile(
    r"\byo'q(?:$| )|\btopilma(?:di|gan)\b|\bmavjud emas\b|\bqaydatsiz\b|\b0 ta\b"
    r"|\b(?:etil|kuzatil|aniqlan)ma(?:gan|di)\b"
)
_GOING_ON = re.compile(r"\byonib tur|\bfiring\b|\bfaol\b|\bochiq\b|\bopen\b|\bhal bo'lmagan\b")
_KNOWN = re.compile(
    r"hozir\w*|ayni|paytda|vaqt\w*|oralig'ida|ichida|uchun|bo'yicha|kuni|soat|utc|tizim(?:da)?"
    r"|yonib|turgan|turibdi|firing|faol|ochiq|open|hal|qilingan|bo'l(?:gan|magan)|yopilgan|resolved"
    r"|holat(?:i|da|dagi|ida|idagi)?|daraja\w*|critical|kritik|jiddiy|warning|xavfsizlik|serverlar\w*"
    r"|server(?:i|da|ida|ning)?|hech|qan(?:day|doy)|bir(?:or|orta|ortasi)?|barcha|jami|ham|va|yoki|ta"
    r"|soni|alert\w*|ogohlantirish\w*|xavotir\w*|xabar\w*|xato\w*|muammo\w*|hodisa\w*|voqea\w*"
    r"|insident\w*|incident\w*|hujjat\w*|yo'q|topilma(?:di|gan)|mavjud|emas|qaydatsiz|qayd"
    r"|(?:etil|kuzatil|aniqlan)ma(?:gan|di)|\d+"
)
_INCIDENT = re.compile(r"\b(?:insident|incident|hujjat)")
_ALERT = re.compile(r"\b(?:alert|ogohlantirish)")
_UNRESOLVED = ("open", "acknowledged", "mitigating")
_CLAUSE = re.compile(r",?\s+(?:lekin|ammo|biroq)\s+", re.IGNORECASE)
SHOWN = 5


def _going_on(block_texts: list[str], kind: str) -> list[dict[str, str]]:
    """Rows of the list blocks that are still firing (alerts) or not resolved (incidents)."""
    tool, states = {
        "alerts": ("list_alerts", ("firing",)),
        "incidents": ("list_incidents", _UNRESOLVED),
    }[kind]
    rows = {
        row["id"]: row
        for block in block_texts
        if postcheck.block_header(block).get("tool") == tool
        for row in postcheck.block_rows(block)
        if row.get("id") and row.get("host") and row.get("holat") in states
    }
    return list(rows.values())


def _false(clause: str, question: str, hosts: tuple[str, ...], blocks: list[str]) -> str | None:
    """What is going on although `clause` denies it, in the scope of the clause and the question."""
    said = normalise(clause)
    if not _DENIED.search(said) or not _GOING_ON.search(said):
        return None
    words = postcheck.TIME.sub(" ", said)
    for host in hosts:
        words = grounding.without_host(words, host)
    if not all(_KNOWN.fullmatch(w) for w in re.findall(r"[^\s,.:;!?()«»\"`*]+", words)):
        return None
    asked = f"{normalise(question)} {said}"
    for kind in ("alerts", "incidents"):
        if (_ALERT if kind == "incidents" else _INCIDENT).search(said):
            continue  # the clause names the other kind
        rows = [r for r in _going_on(blocks, kind) if grounding.in_scope(r, asked, hosts)]
        if not rows:
            continue
        rule = "qoida" if kind == "alerts" else "qoidalar"
        listed = [f"{r['host']}: {r.get(rule) or '-'} ({r.get('daraja')})" for r in rows]
        more = f" va yana {len(rows) - SHOWN} ta" if len(rows) > SHOWN else ""
        name = "yonib turgan alertlar" if kind == "alerts" else "hal bo'lmagan insidentlar"
        return f"Hozir {name} bor (tizim hisobi): {', '.join(listed[:SHOWN])}{more}"
    return None


def corrected(
    answer: str, question: str, hosts: tuple[str, ...], block_texts: list[str]
) -> tuple[str, bool]:
    """The answer with every such false clause replaced, and whether one was."""
    parts = re.split(rf"({postcheck.SENTENCE_END})", answer)
    found = False
    for n in range(0, len(parts), 2):
        join = _CLAUSE.search(parts[n])
        clause, rest = (
            (parts[n][: join.start()], parts[n][join.end() :]) if join else (parts[n], "")
        )
        if fact := _false(clause, question, hosts, block_texts):
            found = True
            space = parts[n][: len(parts[n]) - len(parts[n].lstrip())]
            parts[n] = space + fact + (f". {rest[:1].upper()}{rest[1:]}" if rest else "")
    return "".join(parts), found
