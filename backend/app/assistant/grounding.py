"""List calls stay as wide as the question (Stage 12c, thesis 12 s.12.4).

Live dev runs: the model narrows a list call by itself ("Unda hozir nechta alert bor?" became
db-01 + cpu_high + critical + today) and then truthfully reports that nothing matched. The prompt
already forbids it, so code decides: a filter the question gives no reason for is dropped, a
later call that can only repeat a complete earlier result is not run, and a metric of an unnamed
server is asked back instead of guessed. The hostname filter is `orchestrator.host_scope`."""

import re
from typing import Any

from app.assistant.format import Block
from app.assistant.guard import normalise
from app.assistant.tools import ToolArgs

DEFAULT_HOURS = {"list_alerts": 24, "list_incidents": 168, "list_actions": 168}
LATEST_HOURS = 720

# The question names a period. "sana" alone is the verb "count", "oyna" is a window.
_PERIOD = re.compile(
    r"\b20\d\d\b|\b\d{1,2}[./]\d{1,2}\b"
    r"|\b(?:bugun|indin|soat|hafta|yil|daqiqa|minut|ertalab|kechqurun|tong(?:da|gi)|kun)"
    r"|\bkecha(?:dan|gi|si|lari)?\b|\btun(?:da|gi|i)?\b|\boy(?:da|dagi|lik|i|ning)?\b"
    r"|\bsana(?:si|da|dagi|sida|sidan|dan)\b"
    r"|\b(?:dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba)"
    r"|\b(?:yanvar|fevral|aprel|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr)"
    r"|\b(?:mart|may)(?:da|dagi|ning)?\b"
    r"|\b(?:today|yesterday|tonight|hour|day|week|month|year|minute|since)"
    r"|\b(?:сегодня|вчера|день|дня|дней|недел|месяц|минут|(?:час|год)(?:а|ов|у)?\b)"
)
_LATEST = re.compile(r"\b(?:oxirgi|so'nggi|songgi|last|latest|последн)")
_SEVERITY = {
    "critical": ("critical", "kritik", "jiddiy", "xavfli", "muhim", "критич"),
    "warning": ("warning", "ogohlantiruv", "ogohlantirish daraja", "предупрежд"),
}
# First word of a rule key -> how a question names its subject.
_RULE = {
    "cpu": ("cpu", "protsessor", "yuklama", "yuklan", "процессор"),
    "mem": ("mem", "ram", "xotira", "память", "памят"),
    "disk": ("disk", "bo'sh joy", "диск"),
    "service": ("service", "servis", "xizmat", "сервис", "служб"),
    "ml": ("ml", "anomal"),
}
_PERIOD_FIELDS = ("from_date", "to_date", "since_hours")
# Enough reason to keep reading after a repeated call: the answer needs more than the list.
_DETAILS = re.compile(
    r"sabab|nega\b|nima uchun|izoh|tushuntir|batafsil|postmortem|why|cause|почему"
)

_MANY = re.compile(
    r"serverlar|xostlar|uzellar|tizim|boshqa|qolgan|har bir|barcha|hamma|solishtir|qaysi|jami"
    r"|umumiy"
    r"|\beng\b|yuqori|servers|hosts|\ball\b|\bevery|which|серверы|серверов|все"
)
_ROLE = re.compile(r"fayl|\bweb|\bveb|\bdb\b|baza|database")
_LISTED = re.compile(r"alert|ogohlant|insident|hodisa|\bamal|playbook|incident|action")
_ONE_SERVER = re.compile(r"\b(?:server|host|mashina|uzel)(?:i|ning|da|dagi|imiz|ingiz|imizda)?\b")


def widen(tool: str, args: ToolArgs, question: str) -> tuple[ToolArgs, list[str]]:
    """`args` without the filters the question gives no reason for, and the names of those
    dropped. Asking for the latest incident without a period looks 30 days back."""
    if tool not in DEFAULT_HOURS:
        return args, []
    q = normalise(question)
    drop: dict[str, Any] = {}
    since = getattr(args, "since_hours", None)
    if not _PERIOD.search(q):
        drop = {f: None for f in ("from_date", "to_date") if getattr(args, f, None) is not None}
        if since is not None and since < DEFAULT_HOURS[tool]:
            drop["since_hours"] = since = None
    if (severity := getattr(args, "severity", None)) and not any(
        word in q for word in _SEVERITY[severity]
    ):
        drop["severity"] = None
    if rule := getattr(args, "rule_key", None):
        head = rule.split("_")[0]
        if rule not in q and not any(word in q for word in _RULE.get(head, (head,))):
            drop["rule_key"] = None
    names = sorted(drop)
    if tool == "list_incidents" and since is None and _LATEST.search(q) and not _PERIOD.search(q):
        drop["since_hours"] = LATEST_HOURS
    return (args.model_copy(update=drop) if drop else args), names


def contained(tool: str, args: ToolArgs, reads: list[tuple[str, ToolArgs, Block]]) -> str | None:
    """The block that already holds every row this list call could return: the same tool and
    period, no filter that `args` lacks, and no row cut."""
    if tool not in DEFAULT_HOURS:
        return None
    wanted = args.model_dump()
    for earlier_tool, earlier_args, block in reads:
        if earlier_tool != tool or type(earlier_args) is not type(args) or block.truncated:
            continue
        have = earlier_args.model_dump()
        if all(
            have[name] == value or (name not in _PERIOD_FIELDS and have[name] is None)
            for name, value in wanted.items()
        ):
            return block.block_id
    return None


def needs_details(question: str) -> bool:
    return _DETAILS.search(normalise(question)) is not None


def server_missing(tool: str, question: str) -> bool:
    """A per-server read for a question about one server it does not name. The grammar makes the
    model pick some server, and the answer would then be about that one."""
    q = normalise(question)
    if _MANY.search(q) or _ROLE.search(q) or _LISTED.search(q):
        return False
    if tool == "get_metric_summary":
        return True
    return tool == "get_server_status" and _ONE_SERVER.search(q) is not None
