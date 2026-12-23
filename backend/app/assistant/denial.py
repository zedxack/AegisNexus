"""An answer must not deny what was just read. The 4B model saw two firing alerts that began weeks
ago and wrote "hozirgi vaqt uchun yonib turgan xabarlar topilmadi" (chat-dev2). Code compares such
a clause with the rows of the list blocks and puts the rows in its place.

A true "no" must survive, so everything doubtful is left alone: a clause with an unknown word
("printer uchun ... topilmadi"), a count, another day, or a scope this module cannot check (a
period, a role, "web-01 dan boshqa", a server named only earlier in the answer)."""

import re
from datetime import date

from app.assistant import grounding, postcheck
from app.assistant.guard import normalise

_DENIED = re.compile(
    r"\byo'q(?:$| )(?!emas)|\btopilma(?:di|gan)\b|\bmavjud emas\b|\bqaydatsiz\b|\b0 ta\b"
    r"|\b(?:etil|kuzatil|aniqlan)ma(?:gan|di)\b"
)
_GOING_ON = re.compile(r"\byonib tur|\bfiring\b|\bfaol\b|\bochiq\b|\bopen\b|\bhal bo'lmagan\b")
_KNOWN = re.compile(
    r"hozir\w*|ayni|paytda|vaqt\w*|oralig'ida|ichida|uchun|bo'yicha|kuni|utc|tizim(?:da)?"
    r"|yonib|turgan|turibdi|firing|faol|ochiq|open|hal|qilingan|bo'l(?:gan|magan)|yopilgan|resolved"
    r"|holat(?:i|da|dagi|ida|idagi)?|daraja\w*|critical|kritik|jiddiy|warning|xavfsizlik|serverlar\w*"
    r"|server(?:i|da|ida|ning)?|hech|qan(?:day|doy)|bir(?:or|orta|ortasi)?|barcha|jami|ham|va|yoki|ta"
    r"|soni|alert\w*|ogohlantirish\w*|xavotir\w*|xabar\w*|xato\w*|muammo\w*|hodisa\w*|voqea\w*"
    r"|insident\w*|incident\w*|hujjat\w*|yo'q|topilma(?:di|gan)|mavjud|emas|qaydatsiz|qayd"
    r"|(?:etil|kuzatil|aniqlan)ma(?:gan|di)|0|[-–•]"
)
_SPAN = re.compile(r"\b\d+ soat\b|\bsoat \d+\b")
_NAMES = {
    "alerts": re.compile(r"\b(?:alert|ogohlantirish)"),
    "incidents": re.compile(r"\b(?:insident|incident|hujjat)"),
}
_GOING_ROWS = {
    "alerts": ("list_alerts", "qoida", ("firing",), "yonib turgan alertlar"),
    "incidents": (
        "list_incidents",
        "qoidalar",
        ("open", "acknowledged", "mitigating"),
        "hal bo'lmagan insidentlar",
    ),
}
_OTHER_SCOPE = re.compile(r"\bboshqa|\btashqari|\bother\b|\bexcept\b|\belse\b|\bкроме\b|\bдруг")
_ABOUT = re.compile(r"\b(?:bo'yicha|haqida|about|for|насчет|про)\b")
_CLAUSE = re.compile(r",?\s+(lekin|ammo|biroq|chunki|sababi)\s+", re.IGNORECASE)
_NO_DATA = re.compile(r"ma'lumot\w*\b.*\b(?:yo'q|mavjud emas|topilma(?:di|gan))\b")
SHOWN = 5


def _going_on(
    kind: str, said: str, asked: str, hosts: tuple[str, ...], blocks: list[str]
) -> tuple[str, set[str]]:
    """The rows that are still firing or unresolved, as text, and the ids of their blocks."""
    tool, rule, states, name = _GOING_ROWS[kind]
    listed: dict[str, None] = {}
    used: set[str] = set()
    more = False
    for block in blocks:
        header, rows = postcheck.block_header(block), postcheck.block_rows(block)
        if header.get("tool") != tool:
            continue
        found = [
            f"{r['host']}: {r.get(rule) or '-'} ({r.get('daraja')})"
            for r in rows
            if r.get("host")
            and r.get("holat") in states
            and grounding.in_scope(r, said, asked, hosts)
        ]
        if found:
            listed |= dict.fromkeys(found)
            used |= set(re.findall(r'^<data id="?(\w+)', block))
            more = more or len(rows) < int(header.get("qatorlar", 0))
    if not listed:
        return "", used
    tail = " va boshqalar" if more or len(listed) > SHOWN else ""
    return f"{name} bor (tizim hisobi): {', '.join(list(listed)[:SHOWN])}{tail}", used


def _false(
    clause: str, before: str, question: str, today: date, hosts: tuple[str, ...], blocks: list[str]
) -> tuple[str, set[str]]:
    """What goes on although `clause` denies it, or "" when it may be true."""
    said, asked = normalise(clause), normalise(question)
    if not _DENIED.search(said) or not _GOING_ON.search(said):
        return "", set()
    if any(day != today.isoformat() for day in re.findall(r"\b\d{4}-\d\d-\d\d\b", said)):
        return "", set()
    words = _SPAN.sub(" ", re.sub(r"\b\d{4}-\d\d-\d\d\b|\b\d\d?:\d\d(?::\d\d)?\b", " ", said))
    for host in hosts:
        words = grounding.without_host(words, host)
    if not all(_KNOWN.fullmatch(w) for w in re.findall(r"[^\s,.:;!?()«»\"`*]+", words)):
        return "", set()
    unnamed = asked
    for host in hosts:
        unnamed = grounding.without_host(unnamed, host)
    if (
        _OTHER_SCOPE.search(asked)
        or grounding.ROLE_HOST.search(unnamed)
        or grounding.names_period(question)
        or (_ABOUT.search(asked) and not grounding.names_subject(asked))
    ):
        return "", set()
    if not grounding.named_hosts(f"{asked} {said}", hosts) and grounding.named_hosts(
        normalise(before), hosts
    ):
        return "", set()
    kinds = [k for k, pattern in _NAMES.items() if pattern.search(said)]
    facts: list[str] = []
    used: set[str] = set()
    for kind in kinds or list(_NAMES):
        fact, ids = _going_on(kind, said, asked, hosts, blocks)
        if fact and (kinds or not facts):  # "xabar" may be either: the alerts are enough
            facts.append(fact)
            used |= ids
    return (f"Hozir {'; '.join(facts)}" if facts else ""), used


def corrected(
    answer: str, question: str, today: date, hosts: tuple[str, ...], block_texts: list[str]
) -> tuple[str, list[str]]:
    """The answer with every such false clause replaced, and the blocks the new text rests on."""
    parts = re.split(rf"({postcheck.SENTENCE_END})", answer)
    used: set[str] = set()
    for n in range(0, len(parts), 2):
        join = _CLAUSE.search(parts[n])
        clause, rest = (
            (parts[n][: join.start()], parts[n][join.end() :]) if join else (parts[n], "")
        )
        fact, ids = _false(clause, "".join(parts[:n]), question, today, hosts, block_texts)
        if fact:
            used |= ids
            if (
                join
                and join[1].lower() in ("chunki", "sababi")
                and not _NO_DATA.search(normalise(rest))
            ):
                rest = ""  # it explains what is not so; "no data about the printer" stays
            lead = re.match(r"\s*(?:[-–•]\s+)?", clause)
            if rest and not grounding.named_hosts(rest.split()[0].lower(), hosts):
                rest = rest[0].upper() + rest[1:]
            parts[n] = (lead[0] if lead else "") + fact + (f". {rest}" if rest else "")
    return "".join(parts), sorted(used)
