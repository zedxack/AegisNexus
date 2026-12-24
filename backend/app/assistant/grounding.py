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

NEWEST_NOTE = "faqat eng oxirgisi"
NEW_NOTE = "faqat shu davrda boshlanganlari"
DEFAULT_HOURS = {"list_alerts": 24, "list_incidents": 168, "list_actions": 168}
LATEST_HOURS = 720
NOW_MINUTES = 15  # "now" for a metric: one minute can be empty after a short agent pause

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
# "Hal bo'lmagan" is not "hal bo'lgan".
_NOT_DONE = re.compile(
    r"\b(?:hal (?:bo'l|qilin|etil)|yopil|tuga|tugatil|yakunlan|yechil|tuzatil|tiklan|so'n"
    r"|bartaraf \w+?)ma\w*|\bun(?:resolved|solved)|не ?(?:реш|закры|устран)\w*"
)
_DONE = (
    r"\b(?:resolved|closed|fixed|solved|done|finished|cleared|hal (?:bo'l|qilin|etil)|yopil"
    r"|tuga[gt]|yakunlan|yechil|tuzatil|tiklan|so'ngan|bartaraf|реш|закры|устран|завершен)"
)
_STILL = (
    r"\b(?:open|active|ongoing|current|pending|firing|ochiq|yon(?:ib|ayotgan)|faol|aktiv|hozir|hali"
    r"|davom et|joriy|откры|актив|текущ|сейчас)"
)
_STATE = {
    "resolved": re.compile(_DONE),
    "closed": re.compile(_DONE),
    "acknowledged": re.compile(r"\b(?:acknowledg|tasdiqlan|qabul qilin|принят|подтвержд)"),
    "mitigating": re.compile(r"\b(?:mitigat|bartaraf|yumshat)"),
}
_STILL_RE = re.compile(_STILL)
_ACTIVE = {"open": _STILL_RE, "firing": _STILL_RE}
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
ROLE_HOST = re.compile(r"fayl|\bweb|\bveb|\bdb\b|baza|database")  # a server named by its role
_PERIOD_FIELDS = ("from_date", "to_date", "since_hours")
_OWN_FIELDS = (*_PERIOD_FIELDS, "severity", "rule_key")
# Enough reason to keep reading after a repeated call: the answer needs more than the list.
_DETAILS = re.compile(
    r"sabab|nega\b|nima uchun|\bnima(?:ga|dan)\b|izoh|tushuntir|batafsil|tafsilot|to'liq|nima bo'l"
    r"|solishtir|taqqos|qanday (?:hal|bartaraf|yuz)|postmortem|why|cause|reason|explain|describe"
    r"|detail|compare|what happened|почему|причин|из-за|отчего|зачем|объясн|подробн|сравни"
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

_NOUN = {
    "list_alerts": r"(?:alert|ogohlantirish|алерт)",
    "list_incidents": r"(?:insident|hodisa|incident|инцидент)",
}
# "Oxirgi (hal qilingan) insident", but not "oxirgi 5 kunda ... insident" or "oxirgi insidentlar".
_NEWEST = {
    tool: re.compile(
        r"\b(?:oxirgi|so'nggi|songgi|last|latest|most recent|последн\w+) "
        r"(?:(?:hal (?:qilingan|bo'lgan)|yonib turgan|bo'lgan|ochilgan|ochiq|yopilgan|yechilgan"
        r"|kritik|critical|warning|resolved|closed|open|firing) )*"
        rf"{noun}(?!lar|s\b|ы|ов)"
    )
    for tool, noun in _NOUN.items()
}


def names_period(question: str) -> bool:
    return _PERIOD.search(_GREETING.sub(" ", normalise(question))) is not None


def widen(tool: str, args: ToolArgs, question: str, today: date) -> tuple[ToolArgs, dict[str, Any]]:
    """`args` without the filters the question gives no reason for, and those dropped. Of the
    periods only "today" and one inside the default window are dropped: the default covers them.
    Asking for the latest one without a period looks 30 days back, in any state."""
    q = normalise(question)
    period = names_period(q)
    if tool == "get_metric_summary" and not period:
        minutes = getattr(args, "window_minutes", NOW_MINUTES)
        return (
            (args.model_copy(update={"window_minutes": NOW_MINUTES}), {})
            if (minutes < NOW_MINUTES)
            else (args, {})
        )
    if tool not in DEFAULT_HOURS:
        return args, {}
    given = {k: v for k, v in args.model_dump().items() if v is not None}
    drop: set[str] = set()
    latest = not period and (
        (tool in _NEWEST and _NEWEST[tool].search(q) is not None)
        or (tool == "list_incidents" and _LATEST.search(q) is not None)
    )
    if name := {"list_alerts": "state", "list_incidents": "status"}.get(tool):
        value = given.get(name)
        newest = _NEWEST[tool].search(q)
        if newest and value and value not in _qualified(q[: newest.end()]):
            drop.add(name)  # a state after the noun is asked for: "oxirgi insident yopilganmi?"
        asked = _STATE.get(str(value))
        if asked and not asked.search(_NOT_DONE.sub(" ", q)):
            drop.add(name)
        if (
            (latest or asks_new(tool, args, q))
            and value in _ACTIVE
            and not (_ACTIVE[value].search(q) or _NOT_DONE.search(q))
        ):
            drop.add(name)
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
    if latest and not kept & set(_PERIOD_FIELDS):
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
        if NEWEST_NOTE in block.text:  # one row of many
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


_SUBJECT = {
    "list_alerts": re.compile(r"alert|ogohlant|алерт|тревог|предупрежд"),
    "list_incidents": re.compile(r"insident|hodisa|incident|инцидент"),
    "list_actions": re.compile(r"\bamal(?:lar|i|ni|iy)?\b|playbook|\bactions?\b|действи|плейбук"),
}
_FAMILY = {
    "cpu.": re.compile(r"\b(?:cpu|protsessor|processor|процессор|цп\b)"),
    "mem.": re.compile(r"\b(?:ram|xotira|memory|памят|озу\b)"),
    "disk.": re.compile(r"\b(?:disk|диск)"),
    "swap.": re.compile(r"\bswap"),
}
_AMOUNT = re.compile(r"qancha|necha(?! ?ta)|foiz|%|how much|percent|сколько|процент")
# Every word such a question may consist of. One word more ("kim", "birinchi", "va", "tuzatib") can
# change what is asked, and a list of the dangerous words would never be complete.
_ANY_WORD = (
    r"hozir\w*|hali|ham|endi|unda|shu|o'sha|bu|iltimos|please|menga|men|uchun|now|currently|me|the|an?"
    r"|in|on|of|is|are|was|were|do|does|we|have|has|there|any|jami|hammasi|umumiy|bo'lib|ta|total|all"
    r"|barcha\w*|hamma\w*|edi|ekan\w*|da|dagi|dan|ning|ni|server(?!lari)\w*|qaysi\w*|qayer\w*|which|where"
    r"|what|ayt\w*|ber|bering|ko'rsat(?:ing|ib|chi)?|bir|sana|sanab|sanang|ro'yxat\w*|list|show|give|nechta|necha"
    r"|qancha|soni|number|count|bormi|bor|yo'qmi|mavjud\w*|в|на|по|ли|есть|сейчас|все\w*|сервер\w*"
    r"|каки\w+|како\w+|где|покажи|список|перечисли|сколько"
)
_METRIC_WORD = r"(?:cpu|protsessor|ram|xotira|memory|disk|swap|цп|памят|диск)\w*"
_WORDS = {
    "list": re.compile(
        rf"(?:{_ANY_WORD}|{_METRIC_WORD}"
        r"|alert\w*|ogohlant\w*|insident\w*|hodisa\w*|incidents?|amal(?:lar\w*|i|ni)?|playbook\w*"
        r"|actions?|алерт\w*|инцидент\w*|действи\w*|[a-z]+(?:_[a-z0-9]+)+"
        r"|ochiq\w*|faol|aktiv|yonib|yonayotgan|turibdi|turgan\w*|open|active|firing|hal|qilin\w*|etil\w*"
        r"|bo'l(?:ma\w*|gan\w*|di|dimi)|yopil\w*|resolved|unresolved|closed|открыт\w*|решен\w*|нерешен\w*"
        r"|активн\w*|kritik|critical|warning|jiddiy|xavfli|muhim|shoshilinch|urgent|severity|severe"
        r"|daraja\w*|eng|most|критич\w*|серьезн\w*|xizmat\w*|servis\w*|service|bo'yicha|about|for|by"
        r"|qoida\w*|rule|chiq(?:qan\w*|di|dimi)|ochil\w*|kel(?:gan\w*|di|dimi)|qayd|so'ralgan|bajaril\w*"
        r"|yangi|new|opened|created|start(?:ed)?|appeared|triggered|raised|fired|did|paydo"
        r"|boshlan(?:gan\w*|di|dimi)|muvaffaqiyatli|marta|oxirgi|so'nggi|songgi|last|latest"
        r"|recent|последн\w*|ichida\w*|davomida|during|past|from|until|gacha|biror\w*|h|m|d|ч|мин|за)"
    ),
    "get_server_status": re.compile(
        rf"(?:{_ANY_WORD}|holat\w*|ahvol\w*|vaziyat\w*|qanday|qanaqa|qalay|onlayn\w*|online\w*|oflayn\w*"
        r"|off?layn\w*|offline\w*|ishlayapti\w*|ishlab|turibdi\w*|muammo\w*|nima|up|down|running|working"
        r"|status\w*|problems?|issues?|how|ok|yaxshi\w*|joyida\w*|rol\w*|статус\w*|работает|онлайн|как)"
    ),
    "get_metric_summary": re.compile(
        rf"(?:{_ANY_WORD}|{_METRIC_WORD}|yuklan\w*|yuklama\w*|band|bandlig\w*|foiz\w*|o'rtacha|average"
        r"|usage|used|use|much|how|percent|ishlat\w*|sarf\w*|oxirgi|so'nggi|last|past|daqiqa\w*|minut\w*"
        r"|soat\w*|hours?|minutes?|mins?|ichida\w*|davomida|eng|ko'pi|bilan|max\w*|min|загрузк\w*"
        r"|процент\w*)"
    ),
}
_KIND = re.compile(  # "qanday alertlar", but not "insident qanday hal qilingan"
    r"\b(?:qanday|qanaqa) (?=alert|ogohlant|insident|hodisa|amal)|\bhow many\b"
)
# The items are asked for, not their number, a yes or a no, or the server they are on.
_ITEMS = re.compile(
    r"\bsana(?:b|ng)?\b|ro'yxat|qaysilar|ko'rsat|\b(?:list|show)\b|покажи|перечисл|список|какие"
    r"|\b(?:qaysi|qanday|qanaqa|which|what) "
    r"(?:\w+ )?(?:alert|ogohlant|insident|hodisa|amal|playbook|incident|action)"
)
_ONE_FACT = re.compile(
    r"nech(?:a|ta)|qancha|\bsoni\b|bormi|yo'qmi|bo'ldimi|bo'lganmi|qaysi|qayer|oxirgi|so'nggi|songgi"
    r"|how many|\bany\b|which|where|there|\blast|latest|сколько|есть|какой|каком|последн"
)


_ANY_SERVER = re.compile(
    r"\bqaysi (?:bir )?(?:server|xost|uzel|mashina)|\bqayer|\bkimda|\bwhich (?:server|host)"
    r"|\bwhere\b|на как(?:ом|их) сервер|\bгде\b"
)


def answered_by(tool: str, args: ToolArgs, question: str, known: list[str]) -> bool:
    """What `tool` just returned is all the question asks for, so the next step is the answer. A
    model step costs 25-40 s on the target machine, and the model mostly repeated the same call.
    `known`: the servers the question names. An unknown word means False: the model decides."""
    q = normalise(question).strip(" ?!.")
    if needs_details(q) or "?" in q or len(known) > 1:
        return False
    for host in known:
        q = without_host(q, host)
    named = [name for name, pattern in _SUBJECT.items() if pattern.search(q)]
    metrics = [prefix for prefix, pattern in _FAMILY.items() if pattern.search(q)]
    amount = _AMOUNT.search(q) is not None
    if tool in DEFAULT_HOURS:
        fits = named == [tool] and not (metrics and amount)
    elif tool == "get_metric_summary":
        metric = str(getattr(args, "metric", ""))
        fits = bool(known) and amount and len(metrics) == 1 and metric.startswith(metrics[0])
    else:
        fits = tool == "get_server_status" and bool(known)
    if not fits:
        return False
    return _all_known(tool, q)


def _all_known(tool: str, q: str, extra: re.Pattern[str] | None = None) -> bool:
    """Every word of a normalised question, without its host names, is in the vocabulary."""
    words = [w.strip("'%\"«»()") for w in re.split(r"[\s,;!]+|:(?!\d)", _KIND.sub(" ", q))]
    dates = tool in DEFAULT_HOURS
    plain = _WORDS["list" if dates else tool]
    return all(
        not w
        or plain.fullmatch(w)
        or re.fullmatch(r"\d+", w)
        or (extra and extra.fullmatch(w))
        or (dates and (_PERIOD.search(w) or re.fullmatch(r"[\d.:/-]+", w)))
        for w in words
    )


def without_host(q: str, host: str) -> str:
    return re.sub(rf"(?<![\w-]){re.escape(host)}(?:da|dagi|ning|dan|ni)?(?![\w-])", " ", q)


_NEWEST_WORD = re.compile(
    r"qachon|haqida|ma'lumot\w*|nima|when|about|tell|happen\w*|когда|был\w*|произош\w*"
)
_SEVERAL = re.compile(
    r"\b(?:hamma|barcha|har|all|every|each|все|nech|how many|сколько|since|beri|jami|total|son[iu]"
    r"|number|count)"
)
# A qualifier of "the latest ... incident" -> the arguments that apply it.
_QUALIFIER = {
    r"kritik|critical": {"critical"},
    r"warning": {"warning"},
    r"hal (?:qilingan|bo'lgan)|yechilgan|yopilgan|resolved|closed": {"resolved", "closed"},
    r"ochiq|open|yonib turgan|firing": {"open", "firing"},
}
_NEW = {
    tool: re.compile(rf"\b(?:yangi|new|нов\w+) (?:\w+ )?{noun}") for tool, noun in _NOUN.items()
}
_BEGAN = re.compile(
    r"\b(?:chiq(?:qan|di)|paydo bo'l|boshlan(?:gan|di)|ochil(?:gan|di)|kel(?:gan|di)|yuz ber"
    r"|appeared|start(?:ed)?\b|opened|triggered|raised|fired|появил|возник)"
)


_ASKS_STATE = re.compile(r"(?:is|was|has) ")  # "is the last incident resolved?"


def _qualified(phrase: str) -> set[str]:
    """The argument values that "the latest critical open ..." asks for. "Hal bo'lganmi" asks for
    the state instead of naming it, and is no match."""
    return {
        value
        for words, applied in _QUALIFIER.items()
        if re.search(rf"\b(?:{words})\b", phrase)
        for value in applied
    }


def _about_the_newest(tool: str, q: str) -> str | None:
    """The phrase "the latest (open) incident" of a normalised question without host names, if it
    is all the question is about and every word is known."""
    found = _NEWEST[tool].search(q)
    if found is None or _SEVERAL.search(q) or needs_details(q):
        return None
    rest = q.replace(found[0], " ")
    if any(p.search(rest) for p in (*_SEVERITY.values(), *_RULE.values(), *_SUBJECT.values())):
        return None  # "... disk bo'yicha", "... qaysi playbook bajarilgan"
    if _qualified(rest) and not _ASKS_STATE.match(q):
        return None  # "hal qilingan oxirgi insident", "qachon hal bo'lgan"
    return found[0] if _all_known(tool, q, _NEWEST_WORD) else None


def latest_one(question: str, hosts: tuple[str, ...]) -> tuple[str, str | None, set[str]] | None:
    """(list tool, server, qualifier values) when the whole question is about the latest alert or
    incident: code can answer it from one row."""
    q = " ".join(normalise(question).strip(" ?!.").split())
    if names_period(q):
        return None
    named: list[str] = []
    for host in hosts:
        without = without_host(q, host)
        if without != q:
            named, q = [*named, host], without
    for tool in _NEWEST:
        if len(named) < 2 and (phrase := _about_the_newest(tool, q)):
            return tool, named[0] if named else None, _qualified(phrase)
    return None


def newest_only(tool: str, args: ToolArgs, question: str) -> bool:
    """ "The latest incident" is one row: given the whole list, the model read out another one.
    Only for a whole question the code understands, whose qualifiers ("critical") are in `args`:
    one row of the wrong kind would hide the right one."""
    if tool not in _NEWEST:
        return False
    q = normalise(question).strip(" ?!.")
    given = args.model_dump()
    if given.get("hostname"):
        q = without_host(q, given["hostname"])
    phrase = _about_the_newest(tool, q)
    if phrase is None:
        return False
    values = {given.get("severity"), given.get("state"), given.get("status")}
    return all(
        applied & values
        for words, applied in _QUALIFIER.items()
        if re.search(rf"\b(?:{words})\b", phrase)
    )


_ALERT_FAMILY = {
    "cpu": r"^cpu\.", "mem": r"^(mem|swap)\.", "disk": r"^disk\.", "service": r"^service\.",
}  # fmt: skip


def asked_family(args: ToolArgs, question: str) -> tuple[str, str] | None:
    """(subject, metric pattern) of "is there an alert about memory?". The list held every alert,
    and the model called a disk alert "memory (disk_warn)"; one rule ("disk_warn") would leave out
    "disk_crit". Only for a whole question the code understands."""
    q = normalise(question).strip(" ?!.")
    given = args.model_dump()
    if given.get("hostname"):
        q = without_host(q, given["hostname"])
    if (rule := given.get("rule_key")) and rule in q:
        return None
    found = [name for name in _ALERT_FAMILY if _RULE[name].search(q)]
    if len(found) != 1 or not _all_known("list_alerts", q):
        return None
    return found[0], _ALERT_FAMILY[found[0]]


def named_hosts(text: str, hosts: tuple[str, ...]) -> list[str]:
    return [h for h in hosts if without_host(text, h) != text]


def names_subject(text: str) -> bool:
    return any(pattern.search(text) for pattern in _RULE.values())


def in_scope(row: dict[str, str], clause: str, question: str, hosts: tuple[str, ...]) -> bool:
    """An alert or incident row is about the server, the severity and the subject that `clause`
    names, or `question` where the clause names none."""

    def named(of: dict[str, re.Pattern[str]]) -> tuple[str, ...]:
        found = [tuple(k for k, p in of.items() if p.search(t)) for t in (clause, question)]
        return found[0] or found[1]

    where = named_hosts(clause, hosts) or named_hosts(question, hosts)
    levels, subjects = named(_SEVERITY), named(_RULE)
    rules = (row.get("qoida") or row.get("qoidalar") or "").split(",")
    return (
        (not where or row.get("host") in where)
        and (not levels or row.get("daraja") in levels)
        and (not subjects or any(rule.startswith(subjects) for rule in rules))
    )


def one_period(args: Any, question: str, today: date) -> Any:
    """The model often gives `since_hours` and today's date together, which is refused and costs a
    whole step. "Bugun" keeps the date, anything else the hours."""
    if not isinstance(args, dict) or args.get("since_hours") is None:
        return args
    days = {args[k] for k in ("from_date", "to_date") if args.get(k) is not None}
    if days != {today.isoformat()}:
        return args
    asked_today = re.search(r"\b(?:bugun|today|сегодня)", normalise(question)) is not None
    drop = {"since_hours"} if asked_today else {"from_date", "to_date"}
    return {k: v for k, v in args.items() if k not in drop}


def asks_new(tool: str, args: ToolArgs, question: str) -> bool:
    """Only what BEGAN in the period: "did a new alert appear in the last hour?". A list call also
    returns the older alerts that still fire, and the model reported those as new. As above, only
    for a whole question the code understands: otherwise nothing is left out."""
    if tool not in _NEW:
        return False
    q = " ".join(_GREETING.sub(" ", normalise(question)).strip(" ?!.,").split())
    if host := args.model_dump().get("hostname"):
        q = without_host(q, host)
    if _STILL_RE.search(q) or _NOT_DONE.search(q) or not _all_known(tool, q):
        return False
    began = _BEGAN.search(q) is not None and _PERIOD.search(q) is not None
    return began or _NEW[tool].search(q) is not None


def every_server(tool: str, question: str) -> bool:
    """A list for "which server ...?" is read for all of them, also after the model has looked at
    one server of its own choice."""
    return tool in DEFAULT_HOURS and _ANY_SERVER.search(normalise(question)) is not None


def asks_items(question: str) -> bool:
    q = normalise(question)
    return _ITEMS.search(q) is not None or _ONE_FACT.search(q) is None


def server_missing(tool: str, question: str) -> bool:
    """A per-server read for a question about one server it does not name. The grammar makes the
    model pick some server, and the answer would then be about that one."""
    q = " ".join(normalise(question).strip(" !?.").split())
    if tool == "get_server_status":
        return _ONE_SERVER.fullmatch(q) is not None
    return tool == "get_metric_summary" and not any(
        pattern.search(q) for pattern in (_MANY, _ROLE, _LISTED)
    )
