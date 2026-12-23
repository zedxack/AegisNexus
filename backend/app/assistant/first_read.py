"""Recognize narrow live reads whose first tool and arguments are unambiguous."""

import re
from typing import Any

from app.assistant.grounding import NOW_MINUTES, names_period

_APOSTROPHES = str.maketrans(dict.fromkeys("ʻʼ’‘´", "'"))

_ONLINE = re.compile(
    r"(?:hozir )?qaysi serverlar (?:(?:ishlab )?\(?(?:online|onlayn)\)?(?: turibdi)?|ishlayapti)"
)
_OPEN_INCIDENTS = re.compile(r"ochiq insidentlar (?:soni (?:nima|qancha)|nechta|ro'yxati)")
_ALERTS = re.compile(r"(?:alertlar|ogohlantirishlar) (?:sababi nima|ro'yxati)")
_LATEST_CAUSE = re.compile(
    r"(?:oxirgi|so'nggi|eng so'nggi) insident(?:ning)? sababi (?:nima|qanday)"
)
_STATUS = re.compile(
    r"(?:serveri )?(?:hozir )?(?:(?:holati|ahvoli|roli) (?:nima|qanday|qalay)|qanday holatda"
    r"|onlaynmi|online ?mi|oflaynmi|offline ?mi|ishlayaptimi|ishlab turibdimi"
    r"|(?:nima|qanday|qanaqa|biror) muammo(?:lar)? (?:bor|bormi))"
)
# Why one server is in trouble: its state and firing alerts come first. Only the trouble itself:
# not "nima uchun kerak" (what is it for) and nothing after it.
_CAUSE = re.compile(
    r"(?:hozir )?(?:nega|nima uchun|nima sababdan|nimaga) (?:hozir |juda |bunchalik |shuncha )*"
    r"(?:sekin\w*(?: ishla\w+)?|ishlama\w+|javob berma\w+|qotib \w+|o'chib \w+|o'chgan|oflayn"
    r"|offline|yiqil\w+|yomon(?: ishla\w+)?|band)(?: bo'l(?:yapti|di|gan)| qol(?:di|gan|yapti))?"
)
_INCIDENT_CAUSE = re.compile(
    r"(?:oxirgi |so'nggi )?insident(?:i|ining|ning|ini)? "
    r"(?:sababi (?:nima|qanday)|sababini (?:tushuntir|ayt)\w*(?: ber\w*)?)"
)
_CURRENT = re.compile(
    r"(?P<metric>cpu|protsessor|ram|xotira)(?:si|i|ning)?(?: yuklanishi| bandligi)? "
    r"(?:hozir )?(?:necha foiz|qancha)(?: band)?"
)
_METRIC = re.compile(
    r"oxirgi (?P<minutes>[1-9][0-9]{0,3}) daqiqada (?:o'rtacha )?"
    r"(?P<metric>cpu|ram) (?:yuklanishi|bandligi) qancha"
)
_ROOT_DISK = re.compile(r"/ diski (?:hozir )?(?:necha foiz band|qancha band)")


def plan(question: str, hosts: list[str]) -> tuple[str, dict[str, Any]] | None:
    """A whole-question match leaves compound queries and ambiguous context to the model."""
    q = " ".join(question.lower().translate(_APOSTROPHES).strip(" !?.").split())
    if not hosts:
        if _ONLINE.fullmatch(q):
            return "get_server_status", {"online_only": True}
        if _LATEST_CAUSE.fullmatch(q):
            return "get_incident", {"latest_cause": True}
        if _OPEN_INCIDENTS.fullmatch(q):
            return "list_incidents", {"include_rows": "ro'yxati" in q}
        if _ALERTS.fullmatch(q):
            return "list_alerts", {}
        return None
    if len(hosts) != 1:
        return None
    host = hosts[0]
    if last := re.fullmatch(rf"(.+?)[:,]? {re.escape(host)}", q):  # "Insident sababi nima: web-01"
        q = f"{host} {last[1]}"
    if not q.startswith(host):
        return None
    request = re.sub(r"^(?:da|ning|serverida|serverining) ", "", q[len(host) :].strip())
    if _STATUS.fullmatch(request) or (_CAUSE.fullmatch(request) and not names_period(request)):
        return "get_server_status", {"hostname": host}
    if _INCIDENT_CAUSE.fullmatch(request):
        return "get_incident", {"latest_cause": True, "hostname": host}
    if match := _CURRENT.fullmatch(request):
        cpu = match["metric"] in ("cpu", "protsessor")
        return "get_metric_summary", {
            "hostname": host,
            "metric": "cpu.percent" if cpu else "mem.percent",
            "window_minutes": NOW_MINUTES,
        }
    if match := _METRIC.fullmatch(request):
        metric = {"cpu": "cpu.percent", "ram": "mem.percent"}[match["metric"]]
        return "get_metric_summary", {
            "hostname": host,
            "metric": metric,
            "window_minutes": int(match["minutes"]),
        }
    if _ROOT_DISK.fullmatch(request):
        return "get_metric_summary", {
            "hostname": host,
            "metric": "disk.used_percent",
            "window_minutes": 60,
        }
    return None
