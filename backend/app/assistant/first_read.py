"""Recognize narrow live reads whose first tool and arguments are unambiguous."""

import re
from typing import Any

_APOSTROPHES = str.maketrans(dict.fromkeys("ʻʼ’‘´", "'"))

_ONLINE = re.compile(
    r"(?:hozir )?qaysi serverlar (?:(?:ishlab )?\(?(?:online|onlayn)\)?(?: turibdi)?|ishlayapti)"
)
_OPEN_INCIDENTS = re.compile(r"ochiq insidentlar (?:soni (?:nima|qancha)|nechta|ro'yxati)")
_ALERTS = re.compile(r"(?:alertlar|ogohlantirishlar) (?:sababi nima|ro'yxati)")
_LATEST_CAUSE = re.compile(
    r"(?:oxirgi|so'nggi|eng so'nggi) insident(?:ning)? sababi (?:nima|qanday)"
)
_STATUS = re.compile(r"(?:serveri )?(?:holati|roli) (?:nima|qanday)")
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
    if not q.startswith(host):
        return None
    request = re.sub(r"^(?:da|ning|serverida|serverining) ", "", q[len(host) :].strip())
    if _STATUS.fullmatch(request):
        return "get_server_status", {"hostname": host}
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
