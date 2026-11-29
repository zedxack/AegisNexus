"""Uzbek notification texts (plain text, no markup: alert messages may contain any character)."""

SEVERITY_LABEL = {
    "critical": ("🔴", "KRITIK"),
    "warning": ("🟡", "OGOHLANTIRISH"),
    "info": ("🔵", "MA'LUMOT"),
}


def short_id(incident_id: object) -> str:
    """Last 8 hex chars of the UUID. (UUIDv7 *starts* with a timestamp, so the tail is the
    part that differs between incidents.)"""
    return str(incident_id).replace("-", "")[-8:]


def fmt_duration(seconds: float) -> str:
    total = max(0, round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} soat {minutes} daq" if minutes else f"{hours} soat"
    if minutes:
        return f"{minutes} daq {secs} s" if secs else f"{minutes} daq"
    return f"{secs} s"


def incident_opened(severity: str, hostname: str, title: str, sid: str) -> str:
    icon, label = SEVERITY_LABEL[severity]
    return f"{icon} {label} | {hostname} | {title} | #{sid}"


def incident_escalated(severity: str, hostname: str, title: str, sid: str) -> str:
    icon, label = SEVERITY_LABEL[severity]
    return f"⬆️ {icon} {label} (kuchaydi) | {hostname} | {title} | #{sid}"


NO_DATA_NOTE = "sabab: ma'lumot kelmay qoldi (no_data), muammo tasdiqlanmadi"


def incident_resolved(
    hostname: str, duration_seconds: float, sid: str, reason: str | None = None
) -> str:
    text = f"✅ Hal bo'ldi | {hostname} | davomiyligi {fmt_duration(duration_seconds)} | #{sid}"
    if reason == "no_data":
        text += f" | ⚠️ {NO_DATA_NOTE}"
    return text
