"""Approval security for L3 playbooks (ADR 0006).

* ``callback_data`` = ``<a|r>:<action uuid hex>:<mac>`` where mac = base64url(HMAC-SHA256(key,
  verb + ":" + hex)[:16]) and the key is derived from the configured responder secret with a fixed
  domain-separation label (see KEY_CONTEXT below).
  Fits Telegram's 64-byte limit (2 + 32 + 1 + 22 = 57). Without the secret nobody can forge a
  button for an action id, even if the id is known.
* Only callbacks from the configured chat (message.chat.id == TELEGRAM_CHAT_ID) AND either the
  chat's own user (private chat: from.id == chat id) or an active `users` row with that
  telegram_chat_id and role operator/admin are accepted. Everything else is ignored + audited.
* Deciding is one guarded UPDATE (``status = 'pending_approval' AND approval_expires_at > now``),
  so double clicks, late clicks and CLI/Telegram races cannot execute an action twice.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.config import Settings
from app.responder import messages
from app.responder.engine import audit, blocked_reason, finish_action, issue_step
from app.responder.telegram import TelegramApi, TelegramError

log = logging.getLogger("aegisnexus.responder")
_DATA = re.compile(r"^([ar]):([0-9a-f]{32}):([A-Za-z0-9_-]{22})$")
KEY_CONTEXT = b"aegisnexus/approval/v1"


class ApprovalKeyError(Exception):
    pass


class GuardError(Exception):
    """A process.kill_top step has no pinned target in the dry-run plan (fail closed)."""


def derive_key(settings: Settings) -> bytes:
    if settings.responder_hmac_key is None:
        raise ApprovalKeyError("RESPONDER_HMAC_KEY is not set")
    secret = settings.responder_hmac_key.get_secret_value().encode()
    return hmac.new(secret, KEY_CONTEXT, hashlib.sha256).digest()


def _mac(key: bytes, verb: str, hex_id: str) -> str:
    digest = hmac.new(key, f"{verb}:{hex_id}".encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def make_callback_data(key: bytes, verb: str, action_id: UUID) -> str:
    assert verb in ("a", "r")
    return f"{verb}:{action_id.hex}:{_mac(key, verb, action_id.hex)}"


@dataclass(frozen=True)
class ParsedCallback:
    verb: str  # "a" approve / "r" reject
    action_id: UUID


def parse_callback_data(key: bytes, data: str) -> ParsedCallback | None:
    """None when malformed or the MAC does not verify (constant-time comparison)."""
    m = _DATA.match(data)
    if m is None:
        return None
    verb, hex_id, mac = m.groups()
    if not hmac.compare_digest(mac, _mac(key, verb, hex_id)):
        return None
    return ParsedCallback(verb, UUID(hex_id))


# ----------------------------------------------------------------------------- decisions


@dataclass(frozen=True)
class Decision:
    ok: bool
    message: str  # Uzbek, shown to the user (callback answer / CLI)
    status: str | None = None  # status the action is in after the call


async def decide(
    conn: AsyncConnection,
    settings: Settings,
    now: datetime,
    action_id: UUID,
    *,
    approve: bool,
    actor_type: str,
    actor_id: str,
    user_id: UUID | None = None,
) -> Decision:
    """Approve or reject a pending L3 action. Atomic and idempotent: only the first decision
    wins; later ones (double click, CLI after Telegram, expired) get a refusal."""
    who = f"{actor_type}:{actor_id}"
    if approve:
        server_id = await conn.scalar(
            text("SELECT server_id FROM actions WHERE id = :id"), {"id": action_id}
        )
        why = await blocked_reason(conn, settings, server_id) if server_id else None
        if why is not None:  # the world changed while the question was open: do not execute
            row = (
                await conn.execute(
                    text(
                        "UPDATE actions SET status = 'skipped', phase = 'done', "
                        "finished_at = :now, reason = :r, decided_by = :who WHERE id = :id "
                        "AND status = 'pending_approval' AND phase = 'approval' RETURNING id"
                    ),
                    {"now": now, "r": f"approval refused: {why}", "who": who, "id": action_id},
                )
            ).first()
            if row is not None:
                await audit(conn, now, actor_type, actor_id, "action.approval_refused", action_id,
                            {"reason": why})  # fmt: skip
                return Decision(False, f"Bajarilmadi: {why}", "skipped")
        row = (
            await conn.execute(
                text(
                    "UPDATE actions SET status = 'running', phase = 'steps', approved_at = :now, "
                    "approved_by = :uid, decided_by = :who, started_at = :now, steps_issued = 0 "
                    "WHERE id = :id AND status = 'pending_approval' AND phase = 'approval' "
                    "AND approval_expires_at > :now "
                    "RETURNING id, server_id, steps, plan, incident_id"
                ),
                {"now": now, "uid": user_id, "who": who, "id": action_id},
            )
        ).first()
        if row is None:
            return await _refusal(conn, action_id)
        try:
            steps = guard_steps(row.steps, row.plan or [])
        except GuardError as e:
            await finish_action(conn, settings, now, action_id, status="failed",
                                error=f"no pinned target: {e}", trip_breaker=False)  # fmt: skip
            return Decision(False, "Bajarilmadi: nishon aniqlanmadi", "failed")
        await conn.execute(
            text("UPDATE actions SET steps = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(steps), "id": action_id},
        )
        await audit(conn, now, actor_type, actor_id, "action.approved", action_id,
                    {"decided_by": who, "steps": steps})  # fmt: skip
        issued = await issue_step(
            conn, settings, now, action_id, row.server_id, steps, 0, dry_run=False
        )
        if not issued:
            return Decision(True, "Tasdiqlandi, lekin buyruq yaratib bo'lmadi", "failed")
        return Decision(True, "✅ Tasdiqlandi", "running")
    row = (
        await conn.execute(
            text(
                "UPDATE actions SET status = 'rejected', phase = 'done', finished_at = :now, "
                "decided_by = :who, reason = 'rejected by operator' "
                "WHERE id = :id AND status = 'pending_approval' AND phase = 'approval' "
                "AND approval_expires_at > :now RETURNING id"
            ),
            {"now": now, "who": who, "id": action_id},
        )
    ).first()
    if row is None:
        return await _refusal(conn, action_id)
    await audit(conn, now, actor_type, actor_id, "action.rejected", action_id, {"decided_by": who})
    return Decision(True, "❌ Rad etildi", "rejected")


async def _refusal(conn: AsyncConnection, action_id: UUID) -> Decision:
    status = await conn.scalar(text("SELECT status FROM actions WHERE id = :id"), {"id": action_id})
    if status is None:
        return Decision(False, "Bunday amal topilmadi")
    if status == "expired":
        return Decision(False, "⌛ Muddati o'tgan", status)
    return Decision(False, f"Allaqachon hal qilingan ({status})", status)


def guard_steps(steps: list[dict[str, Any]], plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pin process.kill_top to the pid + name that the dry-run showed to the approver.
    Fails CLOSED: a kill step without a usable dry-run target raises GuardError."""
    out: list[dict[str, Any]] = []
    for i, step in enumerate(steps):
        step = {"type": step["type"], "params": dict(step["params"])}
        if step["type"] == "process.kill_top":
            target = (_json(plan[i].get("output")) or {}).get("target") if i < len(plan) else None
            target = target if isinstance(target, dict) else {}
            if not (
                isinstance(target.get("pid"), int)
                and not isinstance(target.get("pid"), bool)
                and isinstance(target.get("name"), str)
                and target["name"]
            ):
                raise GuardError(f"step {i + 1}: dry-run output has no target pid/name")
            step["params"]["expect_pid"] = target["pid"]
            step["params"]["expect_name"] = target["name"]
        out.append(step)
    return out


def _json(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


# ------------------------------------------------------------------- Telegram callbacks


async def _authorize(
    conn: AsyncConnection, settings: Settings, cb: dict[str, Any]
) -> tuple[bool, str, UUID | None]:
    """(allowed, reason, user_id). The message must be in the configured chat."""
    msg = cb.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id", ""))
    from_id = (cb.get("from") or {}).get("id")
    if not chat_id or chat_id != settings.telegram_chat_id:
        return False, "foreign_chat", None
    if not isinstance(from_id, int):
        return False, "no_sender", None
    if str(from_id) == settings.telegram_chat_id:
        return True, "configured_chat_user", None
    row = (
        await conn.execute(
            text("SELECT id, role FROM users WHERE telegram_chat_id = :t AND is_active"),
            {"t": from_id},
        )
    ).first()
    if row is not None and row.role in ("operator", "admin"):
        return True, "operator_user", row.id
    return False, "unauthorized_user", None


async def handle_callback(
    engine: AsyncEngine,
    settings: Settings,
    tg: TelegramApi,
    key: bytes,
    cb: dict[str, Any],
    now: datetime,
) -> Decision | None:
    """Process one callback_query. Returns the Decision, or None when it was ignored."""
    cb_id = str(cb.get("id", ""))
    from_id = (cb.get("from") or {}).get("id")
    data = str(cb.get("data", ""))
    parsed = parse_callback_data(key, data)

    async with engine.begin() as conn:
        allowed, why, user_id = await _authorize(conn, settings, cb)
        ignore_reason = None if allowed else why
        if allowed and parsed is None:
            ignore_reason = "bad_hmac_or_malformed"
        if ignore_reason is not None:
            await conn.execute(
                text(
                    "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
                    "details) VALUES ('telegram', :a, 'approval.ignored', 'action', :e, "
                    "CAST(:d AS jsonb))"
                ),
                {
                    "a": str(from_id),
                    "e": parsed.action_id.hex if parsed else None,
                    "d": json.dumps(
                        {
                            "reason": ignore_reason,
                            "chat_id": str(((cb.get("message") or {}).get("chat") or {}).get("id")),
                            "data_prefix": data[:2],
                        }
                    ),
                },
            )
            decision = None
        else:
            assert parsed is not None
            decision = await decide(
                conn, settings, now, parsed.action_id,
                approve=parsed.verb == "a", actor_type="telegram",
                actor_id=str(from_id), user_id=user_id,
            )  # fmt: skip
    try:
        if decision is None:
            await tg.answer_callback(cb_id, "Ruxsat yo'q", alert=True)
        else:
            await tg.answer_callback(cb_id, decision.message, alert=not decision.ok)
    except TelegramError:
        pass  # the decision is already stored; a failed answer only leaves a spinner
    return decision


# ------------------------------------------------------------ keeping the message in sync


async def sync_approval_messages(engine: AsyncEngine, tg: TelegramApi | None, now: datetime) -> int:
    """Edit the approval message of every decided action to show the outcome (retried until it
    works, so a Telegram outage does not leave live buttons behind; the decision itself is
    already final and buttons on a decided action are refused anyway)."""
    if tg is None:
        return 0
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, status, reason, decided_by, approval_chat_id, "
                    "approval_message_id, approval_text FROM actions "
                    "WHERE approval_message_id IS NOT NULL AND NOT approval_message_closed "
                    "AND status <> 'pending_approval'"
                )
            )
        ).all()
        await conn.commit()
    done = 0
    for r in rows:
        who = (r.decided_by or "").replace("telegram:", "")
        if r.status == "expired" and (r.reason or "").startswith("alert_resolved"):
            outcome = messages.OUT_SELF_RESOLVED
        else:
            outcome = {
                "rejected": messages.OUT_REJECTED.format(who=who or "?"),
                "expired": messages.OUT_EXPIRED,
            }.get(r.status, messages.OUT_APPROVED.format(who=who or "?"))
        try:
            await tg.edit_message(
                r.approval_chat_id,
                r.approval_message_id,
                messages.approval_outcome(r.approval_text or "", outcome),
            )
        except TelegramError:
            continue
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE actions SET approval_message_closed = true WHERE id = :id"),
                {"id": r.id},
            )
        done += 1
    return done


def approval_deadline(now: datetime, seconds: int) -> datetime:
    return now + timedelta(seconds=seconds)


async def send_approval_messages(
    engine: AsyncEngine, tg: TelegramApi | None, key: bytes | None
) -> int:
    """Post the approval request (with the two HMAC-signed buttons) for every L3 action that is
    waiting and has no message yet. A send that fails is simply retried on the next tick."""
    if tg is None or key is None:
        return 0
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, approval_text FROM actions WHERE phase = 'approval' "
                    "AND status = 'pending_approval' AND approval_message_id IS NULL "
                    "AND approval_text IS NOT NULL ORDER BY requested_at"
                )
            )
        ).all()
        await conn.commit()
    sent = 0
    for r in rows:
        buttons = [
            ("✅ Tasdiqlash", make_callback_data(key, "a", r.id)),
            ("❌ Rad etish", make_callback_data(key, "r", r.id)),
        ]
        try:
            message_id = await tg.send_message(r.approval_text, buttons)
        except TelegramError as e:
            log.warning("approval message for action %s not sent: %s", r.id, e)
            continue
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE actions SET approval_message_id = :m, approval_chat_id = :c "
                    "WHERE id = :id AND approval_message_id IS NULL"
                ),
                {"m": message_id, "c": tg.chat_id, "id": r.id},
            )
        sent += 1
    return sent
