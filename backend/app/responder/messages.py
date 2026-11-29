"""Uzbek texts of the responder (plain text, no markup)."""

import json
from typing import Any

from app.analyzer.messages import fmt_duration, short_id

RISK_NOTE = {"L1": "avtomatik", "L2": "avtomatik + xabar", "L3": "tasdiq bilan"}


def _loads(output: str | None) -> Any:
    if not output:
        return None
    try:
        return json.loads(output)
    except ValueError:
        return None


def _mb(n: object) -> str:
    return f"{float(n) / 2**20:.1f} MB" if isinstance(n, int | float) else "?"


def step_summary(step_type: str, output: str | None) -> str:
    """One short line about what a step did, from the agent's JSON output (best effort)."""
    data = _loads(output)
    if not isinstance(data, dict):
        return step_type
    if step_type == "service.restart":
        return f"servis {data.get('service', '?')} qayta ishga tushirildi"
    if step_type == "disk.cleanup":
        if data.get("dry_run"):
            size = _mb(data.get("matched_bytes"))
            return f"{data.get('matched_files', '?')} ta fayl o'chiriladi ({size})"
        size = _mb(data.get("freed_bytes"))
        return f"{data.get('deleted_files', '?')} ta fayl o'chirildi ({size} bo'shadi)"
    if step_type == "process.kill_top":
        t = data.get("target") or {}
        what = f"{t.get('name', '?')} (pid {t.get('pid', '?')})"
        if data.get("dry_run"):
            extra = f", CPU {t['cpu_percent']}%" if t.get("cpu_percent") is not None else ""
            extra += f", RAM {t['rss_mb']} MB" if t.get("rss_mb") is not None else ""
            return f"{what}{extra} to'xtatiladi"
        return f"{what} to'xtatildi ({data.get('killed_with', '?')})"
    if step_type == "diagnostics.collect":
        return "diagnostika ma'lumotlari yig'ildi"
    return step_type


def approval_request(
    hostname: str, title: str, playbook_name: str, plan_lines: list[str], timeout_s: int, sid: str
) -> str:
    plan = "\n".join(f"  • {line}" for line in plan_lines) or "  • (reja yo'q)"
    return (
        f"🛡 TASDIQ KERAK | {hostname} | #{sid}\n"
        f"Muammo: {title}\n"
        f"Playbook: {playbook_name} (L3)\n"
        f"Dry-run natijasi (hozircha hech narsa o'zgarmadi):\n{plan}\n"
        f"⏱ {fmt_duration(timeout_s)} ichida javob bering, aks holda bekor qilinadi."
    )


def approval_outcome(original: str, outcome: str) -> str:
    return f"{original}\n\n{outcome}"


OUT_APPROVED = "✅ Tasdiqlandi ({who}) — bajarilmoqda"
OUT_REJECTED = "❌ Rad etildi ({who}) — hech narsa o'zgarmadi"
OUT_EXPIRED = "⌛ Muddati o'tdi — bekor qilindi, hech narsa o'zgarmadi"
OUT_SELF_RESOLVED = "ℹ️ Muammo o'zi hal bo'ldi — bekor qilindi, hech narsa o'zgarmadi"


def action_done(
    hostname: str,
    playbook_name: str,
    risk: str,
    lines: list[str],
    post_check: bool | None,
    sid: str,
) -> str:
    check = {True: "✅ post-check o'tdi", False: "❌ post-check o'tmadi", None: "post-check yo'q"}[
        post_check
    ]
    body = "; ".join(lines)
    return f"🛠 Amal bajarildi | {hostname} | {playbook_name} ({risk}) | {body} | {check} | #{sid}"


def action_failed(hostname: str, playbook_name: str, risk: str, error: str, sid: str) -> str:
    return (
        f"🚨 Amal MUVAFFAQIYATSIZ | {hostname} | {playbook_name} ({risk}) | {error} | "
        f"qo'lda aralashuv kerak (qayta urinish yo'q) | #{sid}"
    )


def action_dry_run_failed(hostname: str, playbook_name: str, error: str, sid: str) -> str:
    return (
        f"⚠️ Dry-run bajarilmadi | {hostname} | {playbook_name} | {error} | "
        f"tasdiq so'ralmadi, hech narsa o'zgarmadi | #{sid}"
    )


def circuit_breaker(hostname: str, threshold: int) -> str:
    return (
        f"⛔ Avto-tuzatish TO'XTATILDI | {hostname} | ketma-ket {threshold} ta amal "
        f"muvaffaqiyatsiz | tiklash: servers resume-auto --hostname {hostname}"
    )


def short(action_id: object) -> str:
    return short_id(action_id)
