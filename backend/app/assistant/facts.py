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

from app.assistant.format import Block, num, render_block, utf8_bytes
from app.assistant.tools import (
    ToolContext,
    ToolRefused,
    _emit,
    _record_block,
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
# "How are things now?" as the whole question. A single named server, a day or an extra request
# leaves it to the other paths.
_ALL = r"(?:(?:bu |barcha |hamma )?(?:serverlar|tizim|infratuzilma)(?:imiz)?(?:da|ning|dagi)? )"
_FINE = r"(?:joyidami|yaxshimi|ishlayaptimi|ishlayabdimi|onlaynmi|tinchmi|sog'lommi)"
STATUS_NOW = re.compile(
    rf"(?:hozir )?(?:{_ALL}(?:hozirgi |umumiy |joriy )*(?:holati?|ahvoli?|vaziyat)"
    r"|(?:hozirgi |umumiy |joriy )+(?:holat|ahvol|vaziyat)) (?:nima|qanday|qalay)"
    rf"|(?:hozir )?{_ALL}?(?:hammasi|hamma narsa|barchasi) (?:hozir )?{_FINE}"
    rf"|(?:hozir )?{_ALL}(?:hozir )?{_FINE}"
    rf"|(?:hozir )?{_ALL}?(?:hozir )?(?:(?:qanday|qanaqa|nima|biror|bironta) )?muammo(?:lar)?"
    r" (?:bormi|bor|yo'qmi)"
    r"|(?:is|are) (?:everything|all (?:the )?servers|the system) (?:now )?"
    r"(?:working|ok|okay|fine|up|online|healthy|running)"
    r"|(?:are there )?any (?:problems|issues)|what(?: is|'s) the (?:current |system )*status"
    r"|вс[её] (?:ли )?(?:работает|в порядке)|все серверы (?:работают|онлайн)"
    r"|есть (?:ли )?(?:какие-то )?проблемы"
)
# "Which server has the highest CPU?" as the whole question. The tools read one server at a time, so
# the model looked at one of them and answered from it.
_WHICH = re.compile(
    r"\b(?:qaysi (?:bir )?(?:server|xost|uzel|mashina)\w*|qayerda|kimda"
    r"|which (?:server|host)s?|на как(?:ом|их) сервер\w*)"
)
FLEET = {
    "cpu.percent": ("CPU yuklanishi", "cpu", r"cpu\w*|protsessor\w*|processor|yuklama\w*|yuklan\w*"
                    r"|load|процессор\w*|нагрузк\w*"),
    "mem.percent": ("RAM bandligi", "mem", r"ram\w*|xotira\w*|memory|памят\w*"),
    "disk.used_percent": ("Disk bandligi", "disk", r"disk\w*|joy\w*|storage|диск\w*|мест\w*"),
}  # fmt: skip
_ABOUT = re.compile(
    r"(?:hozir\w*|eng|juda|ko'p\w*|yuqori|baland|katta|past|kam|oz|band|bandligi|bo'sh|foiz\w*|to'la"
    r"|to'l(?:gan|ib|yapti|moqda)|qol(?:yapti|gan|moqda|di)|tuga(?:yapti|b|moqda)|ishlat\w*|sarfla\w*"
    r"|darajasi|ekan|ekanini|ayt\w*|has|is|the|highest|most|lowest|least|high|low|usage|used|full"
    r"|free|space|almost|running|out|of|on|сам\w+|высок\w+|больш\w+|низк\w+|заполнен\w*|мало)"
)
FLEET_MINUTES = 15
FLEET_ROWS = 10
# "Which server is worse off?" over all servers or the ones it names. The model compared two status
# blocks and put a warning above a critical alert.
_WHICH_ONE = re.compile(r"\bqaysi (?:bir)?(?:i|ida|isi|isida|ining|isining)\b|\bwhich\b")
_BAD = re.compile(
    r"\b(?:yomon(?!mas)|og'ir(?!mas)|jiddiy(?!mas)|xavfli(?!mas)|muammo(?!siz)|wors[et]|problem|issue|trouble|хуже|худш|проблем)"
)
_WORSE = re.compile(
    r"(?:ahvol\w*|holat\w*|vaziyat\w*|muammo(?!siz)\w*|yomon(?!mas)\w*|og'ir(?!mas)\w*|jiddiy(?!mas)\w*"
    r"|xavfli(?!mas)\w*|ko'p\w*|eng"
    r"|juda|hozir\w*|bor|ishlayapti\w*|va|yoki|bilan|ham|dan|da|ning|ichida|orasida|ekan\w*|ayt\w*"
    r"|state|shape|condition|problems?|issues?|trouble|worse|worst|off|most|more|has|have|is|in|the|or|and"
    r"|of|server|хуже|худш\w*|сам\w+|больше|всего|состояни\w*|проблем\w*|у|в|и|или)"
)
_CLOSING = re.compile(r",? (?:bilasanmi|bilasizmi|ko'ryapsanmi|ayt|ayting|aytchi)$")
POSTMORTEM = re.compile(r"post-?mortem")
DAY = re.compile(r"(?<!\d)(20\d\d-\d\d-\d\d)(?!\d)")
INCIDENT = re.compile(
    r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|i[0-9a-f]{6})\b"
)
STATUS_BLOCK_BYTES = 4000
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
    kind: Literal["brief", "postmortem", "status", "fleet", "worst"]
    day: date | None = None
    host: str | None = None
    incident: str | None = None
    metric: str = ""
    hosts: tuple[str, ...] = ()
    by_count: bool = False

    @property
    def tool(self) -> str:
        names = {
            "status": "get_server_status",
            "worst": "get_server_status",
            "fleet": "get_metric_summary",
        }
        return names.get(self.kind, f"{self.kind}_facts")

    @property
    def complete(self) -> bool:
        """The computed text is the whole answer: nothing for the model to add."""
        return self.kind in ("status", "fleet", "worst")

    def args(self) -> dict[str, Any]:
        if self.kind == "status":
            return {"overview": True}
        if self.kind == "worst":
            by = "count" if self.by_count else "severity"
            return {"ranked": by} | ({"hosts": list(self.hosts)} if self.hosts else {})
        if self.kind == "fleet":
            return {"metric": self.metric, "all_servers": True, "window_minutes": FLEET_MINUTES}
        if self.kind == "postmortem":
            return {"incident_id": self.incident}
        out: dict[str, Any] = {"day": self.day.isoformat() if self.day else None}
        return out | ({"hostname": self.host} if self.host else {})


def _lower(q: str) -> str:
    q = q.lower()
    for ch in "ʻʼ’‘`´":
        q = q.replace(ch, "'")
    return q


def _fleet_metric(q: str) -> str | None:
    """The metric of a "which server ...?" question, None if a word is left over."""
    rest, which = _WHICH.subn(" ", q)
    words = rest.replace(",", " ").split()
    found = [m for m, (_, _, w) in FLEET.items() if any(re.fullmatch(w, x) for x in words)]
    if which != 1 or len(found) != 1:
        return None
    left = [x for x in words if not re.fullmatch(FLEET[found[0]][2], x)]
    return found[0] if left and all(_ABOUT.fullmatch(x) for x in left) else None


def _compared(q: str, hosts: tuple[str, ...]) -> tuple[str, ...] | None:
    """The servers a "which one is worse off?" question compares (empty: all of them), None if it
    asks something else or a word is left over."""
    named = []
    for host in hosts:
        q, n = re.subn(rf"(?<![\w-]){re.escape(host)}(?:dan|da|ning|mi)?(?![\w-])", " ", q)
        named += [host] if n else []
    rest, which = _WHICH.subn(" ", q)
    if not which and named:  # "qaysi birida" says nothing without the servers
        rest, which = _WHICH_ONE.subn(" ", q)
    words = [w for w in re.split(r"[\s,:]+", rest) if w]
    if which != 1 or len(named) == 1 or not _BAD.search(rest):
        return None
    return tuple(named) if all(_WORSE.fullmatch(w) for w in words) else None


def detect(question: str, hosts: tuple[str, ...], now: datetime) -> Spec | None:
    """A postmortem needs an incident id in the question; a brief a day (a date, "kecha", or
    today) and optionally one named host; the current status neither."""
    q = _lower(question)
    if POSTMORTEM.search(q):
        ids = list(dict.fromkeys(INCIDENT.findall(q)))
        return Spec("postmortem", incident=ids[0]) if len(ids) == 1 else None
    if STATUS_NOW.fullmatch(_CLOSING.sub("", " ".join(q.strip(" ?!.").split()))):
        return Spec("status")
    if metric := _fleet_metric(q.strip(" ?!.")):
        return Spec("fleet", metric=metric)
    if (compared := _compared(q.strip(" ?!."), hosts)) is not None:
        most = re.search(r"\bko'p|\bmost\b|\bmore\b|больше", q) is not None
        return Spec("worst", hosts=compared, by_count=most)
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


def _listed(items: list[str], limit: int = 10) -> str:
    rest = len(items) - limit
    return ", ".join(items[:limit]) + (f" va yana {rest} ta" if rest > 0 else "")


async def _servers_now(ctx: ToolContext) -> tuple[list[Any], list[Any]]:
    """Every active server with its unresolved incidents, and the firing alerts per server."""
    servers = (
        await ctx.conn.execute(
            text(
                "SELECT s.hostname, s.status, "
                "(SELECT count(*) FROM incidents i WHERE i.server_id = s.id "
                "AND i.status IN ('open', 'acknowledged', 'mitigating')) AS incidents "
                "FROM servers s WHERE s.is_active ORDER BY s.hostname"
            )
        )
    ).all()
    alerts = (
        await ctx.conn.execute(
            text(
                "SELECT s.hostname, a.rule_key, a.severity, count(*) AS n FROM alerts a "
                "JOIN servers s ON s.id = a.server_id WHERE s.is_active AND a.state = 'firing' "
                "GROUP BY 1, 2, 3 ORDER BY a.severity, 1, 2"
            )
        )
    ).all()
    return list(servers), list(alerts)


async def _overview_block(ctx: ToolContext, args: dict[str, Any], rows: list[str]) -> Block | None:
    # The model never reads this block, so its size does not depend on the model's tokenizer.
    block = await render_block(
        f"d{ctx.next_block}",
        {
            "tool": "get_server_status",
            **args,
            "ustunlar": "S|host|holat|yonib_turgan_alertlar|hal_bolmagan_insidentlar",
        },
        rows,
        STATUS_BLOCK_BYTES,
        utf8_bytes,
    )
    return (await _record_block(ctx, "get_server_status", block)).block


async def _worst(ctx: ToolContext, spec: Spec) -> tuple[Block, str] | None:
    """Servers in trouble, the worst first. The rule is printed with the answer: an offline server,
    then the number of critical alerts, of warning alerts, of unresolved incidents. "The most
    problems" counts alerts and unresolved incidents first."""
    servers, alerts = await _servers_now(ctx)
    servers = [s for s in servers if not spec.hosts or s.hostname in spec.hosts]
    if not servers:
        return None
    firing: dict[str, list[Any]] = {}
    for a in alerts:
        firing.setdefault(a.hostname, []).append(a)

    def rank(s: Any) -> tuple[int, ...]:
        n = {
            level: sum(a.n for a in firing.get(s.hostname, []) if a.severity == level)
            for level in ("critical", "warning")
        }
        total = n["critical"] + n["warning"] + s.incidents if spec.by_count else 0
        return (total, s.status == "offline", n["critical"], n["warning"], s.incidents,
                s.status != "online")  # fmt: skip

    servers.sort(key=rank, reverse=True)
    lines, rows, fine = [], [], []
    place, last = 0, None
    for n, s in enumerate(servers, 1):
        rules = [
            f"{a.rule_key} ({a.severity})" + (f" x{a.n}" if a.n > 1 else "")
            for a in firing.get(s.hostname, [])
        ]
        rows.append(row("S", s.hostname, s.status, " ".join(rules) or None, s.incidents))
        if not any(rank(s)):
            fine.append(s.hostname)
            continue
        if rank(s) != last:
            place, last = n, rank(s)
        said = [s.status, *rules]
        if s.incidents:
            said.append(f"hal bo'lmagan insidentlar: {s.incidents} ta")
        lines.append(f"{place}. {s.hostname}: {', '.join(said)}")
    if not lines:
        text_ = f"Muammo topilmadi: {_listed(fine)} onlayn, yonib turgan alert va hal bo'lmagan "
        text_ += "insident yo'q."
    else:
        rest = len(lines) - FLEET_ROWS
        text_ = "\n".join(
            [
                "Serverlar ahvoli, "
                + ("muammosi ko'pidan" if spec.by_count else "eng og'iridan")
                + " boshlab:",
                *lines[:FLEET_ROWS],
                *([f"... yana {rest} ta server"] if rest > 0 else []),
                *([f"Muammosiz: {_listed(fine)}"] if fine else []),
                "(Tartib: alertlar va hal bo'lmagan insidentlar soni.)"
                if spec.by_count
                else "(Tartib: oflayn server, critical alertlar, warning alertlar, hal bo'lmagan "
                "insidentlar soni.)",
            ]
        )
    block = await _overview_block(ctx, spec.args(), rows)
    return (block, text_) if block else None


async def _status(ctx: ToolContext) -> tuple[Block, str] | None:
    """Every active server at once. The model has only a per-server status tool and answered
    this from one server (thesis 12 s.12.4)."""
    servers, alerts = await _servers_now(ctx)
    if not servers:
        return None
    firing: dict[str, list[str]] = {}
    for a in alerts:
        times = f" x{a.n}" if a.n > 1 else ""
        firing.setdefault(a.hostname, []).append(f"{a.rule_key} ({a.severity}){times}")
    online = sum(s.status == "online" for s in servers)
    away = [f"{s.hostname} ({s.status})" for s in servers if s.status != "online"]
    incidents = sum(s.incidents for s in servers)
    total = sum(a.n for a in alerts)
    lines = [f"Hozirgi holat: {len(servers)} ta faol serverdan {online} tasi onlayn."]
    if away:
        lines.append(f"- onlayn emas: {_listed(away)}")
    lines.append(
        f"- yonib turgan alertlar: {total} ta"
        + (f". {_listed([f'{h}: {" va ".join(v)}' for h, v in firing.items()])}" if total else "")
    )
    lines.append(
        f"- hal bo'lmagan insidentlar: {incidents} ta"
        + (
            f". {_listed([f'{s.hostname}: {s.incidents}' for s in servers if s.incidents])}"
            if incidents
            else ""
        )
    )
    rows = [
        row("S", s.hostname, s.status, " ".join(firing.get(s.hostname, [])) or None, s.incidents)
        for s in servers
    ]
    block = await _overview_block(ctx, {"overview": True}, rows)
    return (block, "\n".join(lines)) if block else None


async def _fleet(ctx: ToolContext, spec: Spec) -> tuple[Block, str] | None:
    """The newest value of one metric on every active server, highest first, and the firing alerts
    about it. A server without a recent sample is named, never counted as 0."""
    title, rule, _ = FLEET[spec.metric]
    samples = (
        await ctx.conn.execute(
            text(
                "SELECT s.hostname, s.status, m.label, m.value FROM servers s LEFT JOIN LATERAL ("
                "SELECT DISTINCT ON (label) label, value FROM metric_samples "
                "WHERE server_id = s.id AND metric = :m AND ts > :since AND ts <= :now "
                "ORDER BY label, ts DESC"
                ") m ON true WHERE s.is_active ORDER BY m.value DESC NULLS LAST, s.hostname"
            ),
            {
                "m": spec.metric,
                "since": ctx.now - timedelta(minutes=FLEET_MINUTES),
                "now": ctx.now,
            },
        )
    ).all()
    alerts = (
        await ctx.conn.execute(
            text(
                "SELECT s.hostname, a.rule_key, a.metric, a.label, a.severity, a.detector, "
                "a.message, a.observed_value, a.threshold_value "
                "FROM alerts a JOIN servers s ON s.id = a.server_id "
                "WHERE s.is_active AND a.state = 'firing' AND a.rule_key LIKE :r ORDER BY 1, 2, 4"
            ),
            {"r": f"{rule}\\_%"},
        )
    ).all()
    if not samples:
        return None
    top: dict[str, Any] = {}  # the fullest mount point stands for the disks of a server
    for s in samples:
        top.setdefault(s.hostname, s)
    known = [s for s in top.values() if s.value is not None]
    silent = [f"{s.hostname} ({s.status})" for s in top.values() if s.value is None]
    # Both ends are named, so the answer is right for "highest", "lowest" and "most free" alike.
    lines = [
        f"{title}, eng yuqoridan eng pastga (oxirgi {FLEET_MINUTES} daqiqadagi so'nggi o'lchov):"
    ]
    ends = {0: "eng yuqori", len(known) - 1: "eng past"} if len(known) > 1 else {}
    for n, s in enumerate(known):
        if len(known) > FLEET_ROWS and FLEET_ROWS - 1 <= n < len(known) - 1:
            if n == FLEET_ROWS - 1:
                lines.append(f"- ... yana {len(known) - FLEET_ROWS} ta server")
            continue
        notes = [s.label, "" if s.status == "online" else s.status, ends.get(n)]
        said = ", ".join(filter(None, notes))
        lines.append(f"- {s.hostname}: {num(s.value)} %" + (f" ({said})" if said else ""))
    if not known:
        lines = [f"{title} bo'yicha oxirgi {FLEET_MINUTES} daqiqada o'lchov yo'q."]
    elif silent:
        lines.append(f"- o'lchov yo'q: {_listed(silent)}")
    rows = [row("M", s.hostname, s.status, s.label, num(s.value)) for s in top.values()]
    fired = []
    for a in alerts:  # a forecast alert holds seconds, not percent
        value, _, _ = alert_values(
            a.metric, a.detector, a.observed_value, a.threshold_value, a.message
        )
        said = ", ".join(filter(None, [a.severity, value, a.label]))
        fired.append(f"{a.hostname}: {a.rule_key} ({said})")
        rows.append(row("A", a.hostname, a.rule_key, a.severity, a.label, value))
    if fired:
        lines.append(f"- yonib turgan alertlar: {_listed(fired)}")
    header = {
        "tool": spec.tool,
        **spec.args(),
        "ustunlar": "M|host|holat|obyekt|qiymat; A|host|qoida|daraja|obyekt|qiymat",
    }
    block = await render_block(f"d{ctx.next_block}", header, rows, STATUS_BLOCK_BYTES, utf8_bytes)
    res = await _record_block(ctx, spec.tool, block)
    return (res.block, "\n".join(lines)) if res.block else None


async def skeleton(ctx: ToolContext, spec: Spec) -> tuple[Block, str] | None:
    """(facts data block, facts text) or None when there is nothing to compute."""
    try:
        if spec.kind == "status":
            return await _status(ctx)
        if spec.kind == "fleet":
            return await _fleet(ctx, spec)
        if spec.kind == "worst":
            return await _worst(ctx, spec)
        return await (_brief(ctx, spec) if spec.kind == "brief" else _postmortem(ctx, spec))
    finally:
        await ctx.conn.rollback()  # no read transaction stays open while the model generates
