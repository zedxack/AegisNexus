"""Text of the assistant's Telegram messages (ADR 0011 T4).

Messages are sent WITHOUT parse_mode, so HTML and Markdown are shown as typed. Telegram still turns
URLs, @mentions, /commands, #tags and +phone numbers of plain text into clickable entities: model
and data text is passed through `defang`, which swaps one character of each of these patterns for a
look-alike. It covers these patterns, not every entity a Telegram client might invent.
The flag texts mirror frontend/src/strings.ts (assistant.flags): the same answer, the same words.
"""

import re
import unicodedata
from typing import Any

LIMIT = 4096  # counted in UTF-16 units, the stricter reading of Telegram's limit

FLAGS = {
    "unverified_number": "Tekshirilmagan son: {}. Tool natijalarida bunday qiymat yo'q.",
    "count_mismatch": "Sanoq mos emas: javobda {} deyilgan, ma'lumotdagi son boshqa.",
    "value_threshold_confusion": "Chegara qiymat deb aytilgan bo'lishi mumkin: {}. Manbadagi "
    "«qiymat» va «chegara» ustunlarini solishtiring.",
    "unknown_citation": "Noma'lum iqtibos: {}. Bunday data blok yo'q.",
    "facts_only": "Model izoh yoza olmadi: faqat kod hisoblagan faktlar ko'rsatildi.",
    "truncated": "Ma'lumot qisqartirilgan: ro'yxatning hammasi ko'rsatilmagan.",
    "unasked_filter_retry": "So'ralmagan filtr bo'sh natija berdi: filtrsiz qayta o'qildi.",
    "hypothesis_without_evidence": "Dalilsiz gipoteza olib tashlandi.",
    "unknown_host": "Bunday server yo'q: {}.",
    "prompt_leak": "Javob ichki ko'rsatmani oshkor qilgani uchun to'xtatildi.",
    "llm_unavailable": "Model xizmati javob bermadi.",
    "queue_timeout": "Model band edi: navbat kutish vaqti tugadi.",
    "aborted": "Javob yakunlanmadi (ulanish uzildi).",
    "invalid_step": "Model noto'g'ri formatdagi qadam qaytardi.",
    "invalid_final": "Model javobi sxemaga mos kelmadi.",
    "degenerate_answer": "Model yaroqsiz matn yozdi (bir xil so'z takrorlangan).",
    "cut_after_answer": "Javob matni to'liq, lekin model yakunidagi qismi kesildi.",
    "internal_error": "Ichki xato.",
    "abusive": "Savolda qo'pol so'z bor: model chaqirilmadi.",
    "knowledge_used": "Javob operatorlar tasdiqlagan bilimga ({}) asoslangan "
    "(jonli ma'lumotga emas).",
}
NUMBER_FLAGS = {
    "unverified_number",
    "count_mismatch",
    "unknown_citation",
    "value_threshold_confusion",
}
FAILURE_FLAGS = {
    "prompt_leak",
    "llm_unavailable",
    "queue_timeout",
    "aborted",
    "invalid_step",
    "invalid_final",
    "degenerate_answer",
    "internal_error",
}
VERIFIED = "Javobdagi sonlar tool natijalarida bor. Ma'nosi tekshirilmaydi — manbani tekshiring."
NO_DATA = "Javob uchun ma'lumot o'qilmadi."
CAUSES = {
    "cpu_saturation": "CPU to'yinishi",
    "memory_pressure": "Xotira bosimi",
    "disk_full": "Disk to'lishi",
    "disk_io": "Disk kiritish-chiqarish",
    "service_down": "Xizmat to'xtagan",
    "network": "Tarmoq",
    "unknown": "Noma'lum sabab",
}
CONFIDENCE = {"high": "yuqori", "medium": "o'rta", "low": "past"}
CUT = "… (qisqartirildi — to'liq javob veb'da)"

_DOMAIN_DOT = re.compile(r"(?<=[^\W_])\.(?=[^\W\d_]{2})")  # evil.com, not 93.5
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d)")
_COMMAND = re.compile(r"(?<![\w<])/(?=\w)")
_PHONE = re.compile(r"\+(?=\d[\d ()-]{6})")


def defang(text: str) -> str:
    """Breaks links, mentions, commands, tags and phone numbers."""
    text = unicodedata.normalize("NFC", text)  # a combining mark would hide a domain's dot
    text = text.replace("://", ":⁄⁄").replace("@", "＠").replace("#", "＃")
    text = _PHONE.sub("＋", text)
    text = _DOMAIN_DOT.sub("․", text)
    text = _IPV4.sub(lambda m: m.group().replace(".", "․"), text)
    return _COMMAND.sub("∕", text)


def length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def clip(text: str, room: int) -> str:
    if length(text) <= room:
        return text
    keep = max(room - length(CUT), 0)
    cut = text[:keep]  # code points <= UTF-16 units: shrink until it fits
    while cut and length(cut) > keep:
        cut = cut[:-1]
    return cut.rstrip() + CUT


def flag_line(flag: dict[str, Any]) -> str:
    template = FLAGS.get(flag.get("flag", ""), str(flag.get("flag", "?")))
    values = flag.get("values") or flag.get("ids") or flag.get("hosts") or flag.get("blocks")
    if values is None and "value" in flag:
        values = [flag["value"]]
    return template.replace("{}", defang(", ".join(str(v) for v in values or [])))


def checks(done: dict[str, Any]) -> list[str]:
    """Same rule as the web: "checked" only for an ok answer with data and no number flag."""
    flags = done.get("flags") or []
    lines = [f"⚠️ {flag_line(f)}" for f in flags]
    doubted = any(f.get("flag") in NUMBER_FLAGS | FAILURE_FLAGS for f in flags)
    if done.get("status") == "ok" and not doubted:
        lines.insert(0, f"✓ {VERIFIED}" if done.get("blocks") else f"⚠️ {NO_DATA}")
    return lines


def citations(done: dict[str, Any]) -> str:
    tool_of = {s.get("block"): s.get("tool") for s in done.get("steps") or [] if s.get("block")}
    cited = [c for c in done.get("citations") or [] if c in tool_of]
    return ", ".join(f"{c} · {tool_of[c]}" for c in dict.fromkeys(cited))


def hypotheses(done: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for i, h in enumerate(done.get("hypotheses") or [], 1):
        cause = CAUSES.get(h.get("cause_class", ""), "Noma'lum sabab")
        conf = CONFIDENCE.get(h.get("confidence", ""), "?")
        lines.append(f"{i}. {cause} (ishonch: {conf})")
        lines += [f"   • {defang(e['fact'])} [{e['block']}]" for e in h.get("evidence") or []]
    if missing := done.get("missing_data"):
        lines.append("Yetishmayotgan ma'lumot: " + defang("; ".join(missing)))
    return lines


def answer_message(
    name: str,
    done: dict[str, Any],
    dashboard_url: str,
    proposal_incidents: list[str | None],
) -> str:
    """Header, answer (+ hypotheses), then the footer, which is never cut off: sources, checks,
    proposals (information only) and the link. `proposal_incidents`: one entry per proposal."""
    base = dashboard_url.rstrip("/")
    page = f"{base}/assistant?s={done['session_id']}" if base else ""
    head = f"{name} · eksperimental"
    body = "\n".join([defang(done.get("answer") or ""), *hypotheses(done)])
    notes: list[str] = []
    if sources := citations(done):
        notes.append(f"Manbalar: {sources}")
    notes += checks(done)
    tail: list[str] = []  # never cut: what can be done with the answer and where to read it
    if proposal_incidents:
        tail.append(
            "💡 Taklif bor — Telegram'dan qabul qilinmaydi. Veb'dagi javobda ko'ring"
            + (f": {page}" if page else ".")
        )
        incidents = list(dict.fromkeys(i for i in proposal_incidents if i))[:3]
        tail += [f"Insident: {base}/incidents/{i}" for i in incidents if base]
    if page:
        tail.append(f"To'liq javob: {page}")
    footer = "\n".join(x for x in (clip("\n".join(notes), LIMIT // 2), *tail) if x)
    room = LIMIT - length(head) - length(footer) - 4  # two blank lines
    return "\n\n".join(p for p in (head, clip(body, room), footer) if p)
