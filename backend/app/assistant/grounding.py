"""List calls stay as wide as the question (Stage 12c, thesis 12 s.12.4).

Live dev runs: the model narrows a list call by itself ("Unda hozir nechta alert bor?" became
db-01 + cpu_high + critical + today) and then truthfully reports that nothing matched. The prompt
already forbids it, so code decides: a filter the question gives no reason for is dropped, a
later call that can only repeat a complete earlier result is not run, and a metric of an unnamed
server is asked back instead of guessed. The hostname filter is `orchestrator.host_scope`.

The word lists cannot be complete. A missed word makes the read wider, never narrower, but a count
is then the count of the wider read. The rows still carry severity, rule and time, and the model
and the audit note are told what changed."""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any

from app.assistant.guard import normalise

if TYPE_CHECKING:  # tools.py needs `names_period`
    from app.assistant.format import Block
    from app.assistant.tools import ToolArgs

DEFAULT_HOURS = {"list_alerts": 24, "list_incidents": 168, "list_actions": 168}
LATEST_HOURS = 720

# The question names a period. "sana" alone is the verb "count", "oyna" is a window, "marta" is
# "times", "kechikish" is a delay, "kundalik" is "everyday", "tushgan" is "fallen".
_PERIOD = re.compile(
    r"\b20\d\d\b|\b\d{1,2}[./:]\d{1,2}\b"
    r"|\b\d{1,4} ?(?:h|m|d|w|am|pm|ч|м|мин|сек|д)\b"  # "last 2h", "after 3pm", "за 2 ч"
    r"|\b(?:bugun|indin|soat|soniya|sutka|hafta|yil|daqiqa|minut|ertalab|kechqurun|sahar|peshin)"
    r"|\btong(?:da|gi|dan|gacha)?\b|\btush(?:dan|da|gacha|lik)"
    r"|(?<!hozirgi )\bkun(?!dalik)"
    r"|\bkecha(?:dan|gi|si|lari|gacha)?\b|\bkech(?:ki|ga|gacha|dan)\b"
    r"|\btun(?:da|dan|gacha|gi|i)?\b|\boy(?:da|dagi|dan|ga|lar|lik|i|ning)?\b|\bberi\b"
    r"|\bsana(?:si|da|dagi|sida|sidan|dan)\b"
    r"|\b(?:dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba)"
    r"|\b(?:yanvar|fevral|aprel|iyun|iyul|avgust|sent[ay]+br|okt[ay]+br|noyabr|dekabr)"
    r"|\b(?:mart|may)(?:da|dagi|dan|ning)?\b"
    r"|\b(?:today|yesterday|tonight|overnight|night|midnight|morning|evening|noon|afternoon|hour"
    r"|day|week|month|year|minute|since)"
    r"|\b(?:hrs?|mins?|secs?|(?:mon|tues|wednes|thurs|fri|satur|sun)days?)\b"
    r"|\b(?:january|february|march|april|june|july|august|september|october|november|december)"
    r"|\b(?:jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b"
    r"|\b(?:сегодня|вчера|позавчера|день|дня|дней|недел|месяц|минут|сутк|суток|ноч|утр|вечер"
    r"|выходн|полдень|полдня|полноч|полчаса)"
    r"|\b(?:час|год)(?:а|ов|у)?\b|\b(?:понедельник|вторник|сред[ауы]\b|четверг|пятниц|суббот|воскрес)"
    r"|\b(?:январ|феврал|март|апрел|ма[йея]\b|июн|июл|август|сентябр|октябр|ноябр|декабр)"
)
# A greeting names no period: "Xayrli kun, hozir nechta alert bor?"
_GREETING = re.compile(
    r"\bxayrli (?:kun|tong|kech|tun|oqshom)\w*|\bkuningiz (?:xayrli|yaxshi)\w*"
    r"|\byangi yil\w* (?:bilan|muborak)"
    r"|\bgood (?:morning|afternoon|evening|day|night)\b|\bhappy new year\b"
    r"|\bhave a (?:good|nice|great) (?:day|evening|night|week\w*)\b"
    r"|\bдобр(?:ый|ое|ой|ого|ым) (?:день|дня|вечер\w*|утр\w*|ноч\w*)"
)
_LATEST = re.compile(r"\b(?:oxirgi|so'nggi|songgi|last|latest|последн)")
_SEVERITY = {
    "critical": re.compile(
        r"\b(?:crit|kritik|jiddiy|xavfli|muhim|og'ir|shoshilinch|favqulodda|qizil|urgent|severe"
        r"|serious|avariya|high priority|yuqori daraja|критич|серьезн|срочн|важн|опасн|аварийн)"
    ),
    "warning": re.compile(
        r"\b(?:warn|ogohlantiruv|ogohlantirish daraja|sariq|предупрежд|non-?critical|некритич"
        r"|не критич|(?:kritik|critical|jiddiy) (?:bo'lmagan|emas))"
    ),
}
# First word of a rule key -> how a question names its subject.
_RULE = {
    "cpu": re.compile(r"\b(?:cpu|protsessor|processor|yuklama|yuklan|load|процессор|нагрузк|цп\b)"),
    "mem": re.compile(
        r"\bram(?:i|ni|da|dagi|dan|ga|ning)?\b|\b(?:mem|xotira|памят|озу\b|оператив)"
    ),
    "disk": re.compile(r"\b(?:disk|storage|space|joy(?! ?ida)|диск|мест)"),
    "service": re.compile(r"\b(?:servi[cs]|xizmat|to'xta|ishlama|stopped|сервис|служб|останов)"),
    "ml": re.compile(r"\bml\b|\banomal|\bаномал"),
    "server": re.compile(  # server_offline
        r"\b(?:heartbeat|aloqa|signal|off?line?|off?layn|o'ch|uzil|ishlama|yiqil|javob berma"
        r"|down\b|unreachable|связ|недоступ|упал|отключ|оф+лайн)"
    ),
}
_PERIOD_FIELDS = ("from_date", "to_date", "since_hours")
_OWN_FIELDS = (*_PERIOD_FIELDS, "severity", "rule_key")
# Enough reason to keep reading after a repeated call: the answer needs more than the list.
_DETAILS = re.compile(
    r"sabab|nega\b|nima uchun|izoh|tushuntir|batafsil|tafsilot|nima bo'l|solishtir|taqqos"
    r"|postmortem|why|cause|explain|describe|detail|compare|почему|причин|объясн|подробн|сравни"
)

# Some, any or all servers: no single one is missing.
_MANY = re.compile(
    r"serverlar|xostlar|uzellar|tizim|boshqa|qolgan|har bir|barcha|hamma|solishtir|qaysi|jami"
    r"|umumiy|biror|biron|nechta|qayer|qays|kimda|\beng\b|ko'p|yuqori|butun|infratuzilma"
    r"|\bikk(?:ala|ita|ovi)|\buch(?:ala|ta)\b|\d ?ta server|\bserver\w* (?:bor|yo'q)"
    r"|servers|hosts|fleet|infrastructure|\b(?:all|any|every|which|where|how many|most|highest|top"
    r"|both|entire|a server|there)\b"
    r"|серверы|серверов|серверах|инфраструктур"
    r"|\b(?:все|где|как(?:ой|ом|ие|их)|люб|сам[ыао]|есть|об[ае]\b|обоих)"
)
_ROLE = re.compile(r"fayl|\bweb|\bveb|\bdb\b|baza|database")
_LISTED = re.compile(
    r"alert|ogohlant|insident|hodisa|\bamal|playbook|incident|action|алерт|инцидент"
)
# "The server" as the whole subject. "Is any server down?" or "Onlayn server bormi?" is not.
_ONE_SERVER = re.compile(
    r"(?:hozir )?(?:server|host|mashina|uzel)(?:imiz|ingiz)?(?:i|ning|da)? (?:hozir )?"
    r"(?:(?:holati|ahvoli|statusi) (?:nima|qanday|qalay)|qanday|qalay|yaxshimi|joyidami"
    r"|ishlayaptimi|onlaynmi)"
    r"|(?:how is|what is|what's) the server(?:'s)?(?: status| doing)?"
    r"|is the server (?:up|down|ok|online|offline|working|running)"
    r"|как(?:ой)? (?:статус )?сервера?|сервер работает"
)


def names_period(question: str) -> bool:
    return _PERIOD.search(_GREETING.sub(" ", normalise(question))) is not None


def widen(tool: str, args: ToolArgs, question: str, today: date) -> tuple[ToolArgs, dict[str, Any]]:
    """`args` without the filters the question gives no reason for, and those dropped. Of the
    periods only "today" and one inside the default window are dropped: the default covers them.
    Asking for the latest incident without a period looks 30 days back."""
    if tool not in DEFAULT_HOURS:
        return args, {}
    q = normalise(question)
    given = {k: v for k, v in args.model_dump().items() if v is not None}
    drop: set[str] = set()
    period = names_period(q)
    if not period:
        first = given.get("from_date") or given.get("to_date")
        if first == today:
            drop |= {"from_date", "to_date"} & given.keys()
        if given.get("since_hours", LATEST_HOURS) <= DEFAULT_HOURS[tool]:
            drop.add("since_hours")
    if (severity := given.get("severity")) and not _SEVERITY[severity].search(q):
        drop.add("severity")
    if rule := given.get("rule_key"):
        subject = _RULE.get(rule.split("_")[0])
        if rule not in q and not (subject and subject.search(q)):
            drop.add("rule_key")
    update: dict[str, Any] = dict.fromkeys(drop)
    kept = given.keys() - drop
    if (
        tool == "list_incidents"
        and not period
        and _LATEST.search(q)
        and not kept & set(_PERIOD_FIELDS)
    ):
        update["since_hours"] = LATEST_HOURS
    return (args.model_copy(update=update) if update else args), {k: given[k] for k in sorted(drop)}


def contained(tool: str, args: ToolArgs, reads: list[tuple[str, ToolArgs, Block]]) -> str | None:
    """The block that already holds every row this list call could return: the same tool and
    period, no filter that `args` lacks, and no row cut. A severity or rule that passed `widen` is
    the question's own: that call still runs, because its header counts exactly those rows."""
    if tool not in DEFAULT_HOURS:
        return None
    wanted = args.model_dump()
    for earlier_tool, earlier_args, block in reads:
        if earlier_tool != tool or type(earlier_args) is not type(args) or block.truncated:
            continue
        have = earlier_args.model_dump()
        if all(
            have[name] == value or (name not in _OWN_FIELDS and have[name] is None)
            for name, value in wanted.items()
        ):
            return block.block_id
    return None


def needs_details(question: str) -> bool:
    return _DETAILS.search(normalise(question)) is not None


def server_missing(tool: str, question: str) -> bool:
    """A per-server read for a question about one server it does not name. The grammar makes the
    model pick some server, and the answer would then be about that one."""
    q = " ".join(normalise(question).strip(" !?.").split())
    if tool == "get_server_status":
        return _ONE_SERVER.fullmatch(q) is not None
    return tool == "get_metric_summary" and not any(
        pattern.search(q) for pattern in (_MANY, _ROLE, _LISTED)
    )
