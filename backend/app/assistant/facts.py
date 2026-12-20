"""ADR 0011 T2 ("hisob kodda, til modelda"): the facts of a daily brief and of a postmortem are
computed here, in SQL, and put at the top of the answer deterministically; the model only writes
a short comment (and, for a postmortem, the root-cause hypotheses). It never sees an instruction
to restate them and it cannot change them: the skeleton text is built from the query rows, not
from the model's output.

Definitions are the ones of the evaluation's truth queries (docs/assistant/eval/v2): a day is a
UTC calendar day [00:00, 24:00) of `detected_at` (incidents), `started_at` (alerts) and
`requested_at` (actions); an incident's duration is resolved_at - detected_at in whole minutes
(half up); its alerts are the alerts linked to it. Only columns granted to the read-only role
(migration 0010) are read.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import text

from app.assistant.format import Block
from app.assistant.tools import (
    ToolContext,
    ToolRefused,
    _emit,
    alert_values,
    before_data,
    dur,
    minutes_half_up,
    ref,
    resolve_id,
    row,
)

BRIEF_WORDS = ("brif", "brief", "kunlik hisobot", "kunlik xulosa")
TODAY_STATUS = re.compile(r"bugungi (?:umumiy )?(?:holat|vaziyat) (?:nima|qanday)")
POSTMORTEM = re.compile(r"post-?mortem")
DAY = re.compile(r"(?<!\d)(20\d\d-\d\d-\d\d)(?!\d)")
INCIDENT = re.compile(
    r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|i[0-9a-f]{6})\b"
)
OPEN = ("open", "acknowledged", "mitigating")
NOT_ONE_DAY = (
    "hafta",
    "oy ",
    "oylik",
    "oyi",
    "oydagi",
    "oralig",
    " gacha",
    " dan beri",
    "davomida",
)

INSTRUCTION = {
    "brief": (
        "Yuqoridagi {block} bloki — tizim kodda hisoblagan brif faktlari; ular javobning boshiga "
        "o'zgarishsiz avtomatik qo'yiladi. Siz faqat qisqa izoh yozing (1–3 gap: asosiy kuzatuv "
        "va keyingi qadam), bu sonlarni qayta yozmang va o'zgartirmang. Kerak bo'lsa yana tool "
        'chaqiring; javob "answer", citations ichida {block}.'
    ),
    "postmortem": (
        "Yuqoridagi {block} bloki — tizim kodda hisoblagan postmortem faktlari (server, vaqtlar, "
        "davomiylik, alertlar, amallar); ular javobning boshiga o'zgarishsiz avtomatik qo'yiladi. "
        'Siz "explain" bilan ildiz sabab gipotezalarini ({block} dagi alert qatorlari dalil) va '
        "qisqa izoh (ta'sir, keyingi qadamlar) yozing; bu sonlarni qayta yozmang va "
        "o'zgartirmang."
    ),
}


@dataclass(frozen=True)
class Spec:
    kind: Literal["brief", "postmortem"]
    day: date | None = None
    host: str | None = None
    incident: str | None = None

    def args(self) -> dict[str, Any]:
        if self.kind == "postmortem":
            return {"incident_id": self.incident}
        out: dict[str, Any] = {"day": self.day.isoformat() if self.day else None}
        return out | ({"hostname": self.host} if self.host else {})


def _lower(q: str) -> str:
    q = q.lower()
    for ch in "ʻʼ’‘`´":
        q = q.replace(ch, "'")
    return q


def detect(question: str, hosts: tuple[str, ...], now: datetime) -> Spec | None:
    """A postmortem needs an incident id in the question; a brief a day (a date, "kecha", or
    today) and optionally one named host."""
    q = _lower(question)
    if POSTMORTEM.search(q):
        ids = list(dict.fromkeys(INCIDENT.findall(q)))
        return Spec("postmortem", incident=ids[0]) if len(ids) == 1 else None
    if not any(w in q for w in BRIEF_WORDS) and not TODAY_STATUS.fullmatch(q.strip(" ?!.")):
        return None
    days = list(dict.fromkeys(DAY.findall(q)))
    if len(days) > 1 or any(w in q + " " for w in NOT_ONE_DAY):
        return None  # a range, a week or a month: not one computed day (the model path)
    today = now.astimezone(UTC).date()
    try:
        day = date.fromisoformat(days[0]) if days else None
    except ValueError:
        return None
    if day is None:
        day = today - timedelta(days=1) if "kecha" in q else today
    named = [h for h in hosts if re.search(rf"(?<![\w-]){re.escape(h)}(?!\d)", q)]
    if len(named) > 1:
        return None  # several hosts: the model path (one computed host or the whole day only)
    return Spec("brief", day=day, host=named[0] if named else None)


minutes = minutes_half_up  # one rounding rule for get_incident and the postmortem facts


async def _brief(ctx: ToolContext, spec: Spec) -> tuple[Block, str] | None:
    assert spec.day is not None
    if spec.day > ctx.now.astimezone(UTC).date():
        return None
    before_data(ctx, spec.day)  # a day before the data: "no data", never "0 insident"
    start = datetime(spec.day.year, spec.day.month, spec.day.day, tzinfo=UTC)
    p = {"h": spec.host, "a": start, "b": start + timedelta(days=1)}
    host = "(CAST(:h AS text) IS NULL OR s.hostname = :h)"
    inc = (
        await ctx.conn.execute(
            text(
                "SELECT count(*) AS n, count(*) FILTER (WHERE i.severity = 'critical') AS crit, "
                "count(*) FILTER (WHERE i.status IN ('open', 'acknowledged', 'mitigating')) "
                "AS still_open FROM incidents i JOIN servers s ON s.id = i.server_id "
                f"WHERE {host} AND i.detected_at >= :a AND i.detected_at < :b"
            ),
            p,
        )
    ).one()
    per_host = (
        await ctx.conn.execute(
            text(
                "SELECT s.hostname, count(*) AS n FROM incidents i JOIN servers s ON "
                f"s.id = i.server_id WHERE {host} AND i.detected_at >= :a AND i.detected_at < :b "
                "GROUP BY 1 ORDER BY count(*) DESC, 1"
            ),
            p,
        )
    ).all()
    alerts = await ctx.conn.scalar(
        text(
            "SELECT count(*) FROM alerts a JOIN servers s ON s.id = a.server_id "
            f"WHERE {host} AND a.started_at >= :a AND a.started_at < :b"
        ),
        p,
    )
    acts = (
        await ctx.conn.execute(
            text(
                "SELECT x.status, count(*) AS n FROM actions x JOIN servers s ON "
                f"s.id = x.server_id WHERE {host} AND x.requested_at >= :a AND x.requested_at < :b "
                "GROUP BY 1 ORDER BY count(*) DESC, 1"
            ),
            p,
        )
    ).all()
    n_acts = sum(r.n for r in acts)
    by_status = ", ".join(f"{r.status} {r.n}" for r in acts)
    where = f"{spec.day.isoformat()} UTC" + (
        f", {spec.host}" if spec.host else ", barcha serverlar"
    )
    lines = [
        f"Faktlar (tizim hisobi, {where}):",
        f"- insidentlar: {inc.n} ta",
        f"- kritik insidentlar: {inc.crit} ta",
        f"- hali ochiq qolganlari: {inc.still_open} ta",
        f"- alertlar: {alerts} ta",
        f"- amallar: {n_acts} ta" + (f" ({by_status})" if acts else ""),
    ]
    rows = [
        f"F|insidentlar|{inc.n}",
        f"F|kritik_insidentlar|{inc.crit}",
        f"F|ochiq_insidentlar|{inc.still_open}",
        f"F|alertlar|{alerts}",
        f"F|amallar|{n_acts}",
        *(f"X|{r.status}|{r.n}" for r in acts),
    ]
    if spec.host is None and per_host:
        top = per_host[0]
        lines.append(f"- eng ko'p insidentli server: {top.hostname} ({top.n} ta)")
        lines.append("- serverlar bo'yicha: " + ", ".join(f"{r.hostname} {r.n}" for r in per_host))
        rows += [f"H|{r.hostname}|{r.n}" for r in per_host]
    res = await _emit(
        ctx, "brief_facts", spec.args(), "F|fakt|son; X|amal_holati|son; H|host|insidentlar", rows,
        [],
    )  # fmt: skip
    return (res.block, "\n".join(lines)) if res.block else None


async def _postmortem(ctx: ToolContext, spec: Spec) -> tuple[Block, str] | None:
    assert spec.incident is not None
    try:
        iid = await resolve_id(ctx.conn, "i", spec.incident)
    except ToolRefused:
        return None  # the model gets the question as it is and finds out itself
    inc = (
        await ctx.conn.execute(
            text(
                "SELECT i.id, s.hostname, i.severity, i.status, i.detected_at, i.resolved_at "
                "FROM incidents i JOIN servers s ON s.id = i.server_id WHERE i.id = :i"
            ),
            {"i": iid},
        )
    ).one()
    alerts = (
        await ctx.conn.execute(
            text(
                "SELECT rule_key, metric, label, severity, detector, message, observed_value, "
                "threshold_value, started_at "
                "FROM alerts WHERE incident_id = :i ORDER BY started_at"
            ),
            {"i": iid},
        )
    ).all()
    acts = (
        await ctx.conn.execute(
            text(
                "SELECT p.key, x.status, x.risk_level FROM actions x JOIN playbooks p ON "
                "p.id = x.playbook_id WHERE x.incident_id = :i ORDER BY x.requested_at"
            ),
            {"i": iid},
        )
    ).all()
    rules = ", ".join(dict.fromkeys(a.rule_key for a in alerts))
    when = "%Y-%m-%d %H:%M:%S UTC"
    lines = [
        f"Faktlar (tizim hisobi, insident {ref('i', inc.id)}):",
        f"- server: {inc.hostname}",
        f"- daraja: {inc.severity}; holat: {inc.status}",
        f"- aniqlandi: {inc.detected_at.astimezone(UTC).strftime(when)}",
    ]
    if inc.resolved_at is not None:
        lines += [
            f"- hal bo'ldi: {inc.resolved_at.astimezone(UTC).strftime(when)}",
            f"- davomiyligi: {minutes(inc.detected_at, inc.resolved_at)} daqiqa "
            f"({dur(inc.detected_at, inc.resolved_at)})",
        ]
    else:
        lines.append("- davomiyligi: hali hal bo'lmagan")
    lines.append(f"- alertlar: {len(alerts)} ta" + (f" ({rules})" if rules else ""))
    lines.append(
        f"- amallar: {len(acts)} ta"
        + (f" ({'; '.join(f'{x.key} — {x.status}' for x in acts)})" if acts else "")
    )
    rows = [
        f"I|{ref('i', inc.id)}|{inc.hostname}|{inc.severity}|{inc.status}|"
        f"{minutes(inc.detected_at, inc.resolved_at) if inc.resolved_at else '-'}",
        *(
            row(
                "A",
                a.rule_key,
                a.label,
                a.severity,
                *alert_values(a.metric, a.detector, a.observed_value, a.threshold_value, a.message),
            )
            for a in alerts
        ),
        *(f"X|{x.key}|{x.status}|{x.risk_level}" for x in acts),
    ]
    res = await _emit(
        ctx, "postmortem_facts", {"incident_id": ref("i", inc.id)},
        "I|id|host|daraja|holat|davomiylik_daqiqa; A|qoida|obyekt|daraja|qiymat|chegara|kutilgan; "
        "X|playbook|holat|xavf", rows, [inc.detected_at, inc.resolved_at],
    )  # fmt: skip
    return (res.block, "\n".join(lines)) if res.block else None


async def skeleton(ctx: ToolContext, spec: Spec) -> tuple[Block, str] | None:
    """(facts data block, facts text) or None when there is nothing to compute."""
    try:
        return await (_brief(ctx, spec) if spec.kind == "brief" else _postmortem(ctx, spec))
    finally:
        await ctx.conn.rollback()  # no read transaction stays open while the model generates
