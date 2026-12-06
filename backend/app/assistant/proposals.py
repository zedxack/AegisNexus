"""Action proposals (ADR 0011 s.5). The assistant only PROPOSES: `propose_action` writes one
row into `assistant_proposals` and nothing else. A human operator/admin accepts it, and acceptance
goes through the responder's own code path, unchanged:

  firing alert of the proposal's server  ->  `playbook_eligible` (trigger, statistical-safety,
  role: the same function the automatic matcher uses)  ->  `_create_action` (which runs
  `_skip_reason`: kill switch, maintenance, circuit breaker, watch-only, cooldown, rate limit...)

so the risk level is the playbook's own (never lowered), an L3 action waits in
`pending_approval` and is approved ONLY through `responder.approvals.decide()`.

Because the responder's matcher already creates an action (or a recorded `skipped` one) for every
eligible (firing alert, playbook) pair on its next tick, acceptance often finds that action
already there: then the proposal is accepted with outcome `already_exists` and points to it.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.assistant.tools import ProposeAction, ToolRefused, resolve_id
from app.auth.audit import audit_event
from app.core.config import Settings
from app.responder.engine import _create_action, firing_alerts, playbook_eligible
from app.responder.playbooks import DbPlaybook, enabled_playbooks


@dataclass(frozen=True)
class Actor:
    """Who acts: a dashboard user (actor_type user, actor_id username) or the host CLI."""

    actor_type: str  # "user" | "system"
    actor_id: str
    role: str  # viewer | operator | admin
    user_id: UUID | None = None
    ip: str | None = None

    @property
    def can_propose(self) -> bool:
        return self.role in ("operator", "admin")


class ProposalError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def pref(id_: UUID) -> str:
    return "p" + id_.hex[-6:]


async def _playbook(conn: AsyncConnection, key: str) -> DbPlaybook | None:
    return next((p for p in await enabled_playbooks(conn) if p.playbook.key == key), None)


async def expire_due(engine: AsyncEngine, now: datetime) -> int:
    """Pending proposals past their deadline become `expired` (audited). Called lazily before
    every list/accept/reject/ask, so no background task is needed."""
    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                text(
                    "UPDATE assistant_proposals SET status = 'expired', decided_at = :now, "
                    "decided_by = 'system' WHERE status = 'pending' AND expires_at <= :now "
                    "RETURNING id, "
                    "playbook_key, hostname"
                ),
                {"now": now},
            )
        ).all()
        for r in rows:
            await audit_event(
                conn,
                now,
                actor_id="assistant",
                actor_type="system",
                action="assistant.proposal.expired",
                entity_type="assistant_proposal",
                entity_id=r.id,
                details={"playbook": r.playbook_key, "hostname": r.hostname},
            )
    return len(rows)


async def create(
    engine: AsyncEngine,
    ro: AsyncConnection,
    settings: Settings,
    now: datetime,
    actor: Actor,
    session_id: UUID,
    args: ProposeAction,
    citations: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Records a proposal when the playbook can act on a firing alert of that host right now.
    Returns the (header, rows) of the tool result the model sees."""
    if not actor.can_propose:
        raise ToolRefused("bu foydalanuvchi (viewer) amal taklif qila olmaydi")
    alert_id = await resolve_id(ro, "a", args.alert_id) if args.alert_id else None
    async with engine.begin() as conn:
        pb = await _playbook(conn, args.playbook_key)
        server_id = await conn.scalar(
            text("SELECT id FROM servers WHERE hostname = :h AND is_active"), {"h": args.hostname}
        )
        if pb is None or server_id is None:
            raise ToolRefused("playbook yoki server topilmadi")
        eligible = [
            a
            for a in await firing_alerts(conn, server_id)
            if playbook_eligible(a, pb) and (alert_id is None or a.id == alert_id)
        ]
        if not eligible:
            return {
                "natija": "taklif yaratilmadi",
                "sabab": "bu playbook mos keladigan yonib turgan alert yo'q",
                "playbook": args.playbook_key,
                "hostname": args.hostname,
            }, []
        alert = eligible[0]
        expires = now + timedelta(seconds=settings.assistant_proposal_ttl_seconds)
        pid = await conn.scalar(
            text(
                "INSERT INTO assistant_proposals (session_id, requested_by, playbook_key, "
                "hostname, "
                "server_id, alert_id, reason, citations, expires_at, created_at) VALUES (:s, :by, "
                ":k, :h, "
                ":srv, "
                ":al, :r, CAST(:ci AS jsonb), :exp, :now) RETURNING id"
            ),
            {
                "s": session_id,
                "by": actor.actor_id,
                "k": args.playbook_key,
                "h": args.hostname,
                "srv": server_id,
                "al": alert.id,
                "r": args.reason,
                "exp": expires,
                "ci": json.dumps(citations or []),
                "now": now,
            },
        )
        await audit_event(
            conn,
            now,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
            action="assistant.proposal.created",
            entity_type="assistant_proposal",
            entity_id=pid,
            ip=actor.ip,
            details={
                "playbook": args.playbook_key,
                "hostname": args.hostname,
                "alert_id": str(alert.id),
                "risk": pb.playbook.risk_level,
                "session_id": str(session_id),
            },
        )
    return {
        "natija": "taklif yaratildi (hech narsa bajarilmadi)",
        "taklif": pref(pid),
        "playbook": args.playbook_key,
        "hostname": args.hostname,
        "xavf": pb.playbook.risk_level,
        "keyingi_qadam": "operator qabul qilishi kerak",
        "eskiradi_daqiqada": settings.assistant_proposal_ttl_seconds // 60,
    }, []


@dataclass
class Accepted:
    proposal_id: UUID
    outcome: str  # created | already_exists | <skip reason>
    action_id: UUID | None
    action_status: str | None
    risk_level: str  # of the action itself when there is one, else of the playbook
    note: str | None = None


DECIDE_NOTE = (
    "Bu amal operator tasdig'ini kutmoqda (L3): tasdiq faqat decide() yo'li orqali — Telegram "
    "tugmasi, veb (/api/v1/actions/{id}/approve) yoki CLI (actions approve {id}). Yordamchi va "
    "taklifni qabul qilish uni tasdiqlamaydi."
)


def accepted_note(action_id: UUID | None, status: str | None) -> str | None:
    return DECIDE_NOTE.format(id=action_id) if status == "pending_approval" else None


async def accept(
    engine: AsyncEngine, settings: Settings, now: datetime, proposal_id: UUID, actor: Actor
) -> Accepted:
    if not actor.can_propose:
        raise ProposalError(403, "faqat operator yoki admin taklifni qabul qila oladi")
    await expire_due(engine, now)
    async with engine.begin() as conn:
        p = (
            await conn.execute(
                text(
                    "SELECT id, status, playbook_key, server_id, alert_id FROM assistant_proposals "
                    "WHERE id = :i FOR UPDATE"
                ),
                {"i": proposal_id},
            )
        ).one_or_none()
        if p is None:
            raise ProposalError(404, "taklif topilmadi")
        if p.status != "pending":
            raise ProposalError(409, f"taklif holati: {p.status}")
        pb = await _playbook(conn, p.playbook_key)
        if pb is None:
            raise ProposalError(409, "playbook endi yoqilmagan")
        candidates = [
            a
            for a in await firing_alerts(conn, p.server_id)
            if playbook_eligible(a, pb) and (p.alert_id is None or a.id == p.alert_id)
        ]
        if not candidates:
            raise ProposalError(409, "mos yonib turgan alert endi yo'q (taklif kutishda qoladi)")
        alert = candidates[0]
        # The responder's own path: _skip_reason inside, the playbook's own risk level.
        result = await _create_action(conn, settings, now, alert, pb)
        act = (
            await conn.execute(
                text(
                    "SELECT id, status, risk_level FROM actions "
                    "WHERE alert_id = :a AND playbook_id = :p"
                ),
                {"a": alert.id, "p": pb.id},
            )
        ).one_or_none()
        outcome = "already_exists" if result is None else result
        await conn.execute(
            text(
                "UPDATE assistant_proposals SET status = 'accepted', outcome = :o, action_id = "
                ":act, "
                "alert_id = :al, decided_by = :by, decided_at = :now WHERE id = :i"
            ),
            {
                "o": outcome,
                "act": act.id if act else None,
                "al": alert.id,
                "by": actor.actor_id,
                "now": now,
                "i": proposal_id,
            },
        )
        await audit_event(
            conn,
            now,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
            action="assistant.proposal.accepted",
            entity_type="assistant_proposal",
            entity_id=proposal_id,
            ip=actor.ip,
            details={
                "outcome": outcome,
                "action_id": str(act.id) if act else None,
                "risk": act.risk_level if act else pb.playbook.risk_level,
            },
        )
    return Accepted(
        proposal_id,
        outcome,
        act.id if act else None,
        act.status if act else None,
        act.risk_level if act else pb.playbook.risk_level,
        accepted_note(act.id if act else None, act.status if act else None),
    )


async def reject(engine: AsyncEngine, now: datetime, proposal_id: UUID, actor: Actor) -> None:
    if not actor.can_propose:
        raise ProposalError(403, "faqat operator yoki admin taklifni rad eta oladi")
    await expire_due(engine, now)
    async with engine.begin() as conn:
        st = await conn.scalar(
            text("SELECT status FROM assistant_proposals WHERE id = :i FOR UPDATE"),
            {"i": proposal_id},
        )
        if st is None:
            raise ProposalError(404, "taklif topilmadi")
        if st != "pending":
            raise ProposalError(409, f"taklif holati: {st}")
        await conn.execute(
            text(
                "UPDATE assistant_proposals SET status = 'rejected', decided_by = :by, "
                "decided_at = :now WHERE id = :i"
            ),
            {"by": actor.actor_id, "now": now, "i": proposal_id},
        )
        await audit_event(
            conn,
            now,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
            action="assistant.proposal.rejected",
            entity_type="assistant_proposal",
            entity_id=proposal_id,
            ip=actor.ip,
            details={},
        )


async def list_proposals(
    engine: AsyncEngine, now: datetime, status: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    await expire_due(engine, now)
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT p.id, p.status, p.playbook_key, p.hostname, p.alert_id, p.reason, "
                "p.outcome, "
                "p.action_id, p.requested_by, p.decided_by, p.created_at, p.expires_at, "
                "p.decided_at, "
                "pb.risk_level FROM assistant_proposals p "
                "LEFT JOIN playbooks pb ON pb.key = p.playbook_key "
                "WHERE (CAST(:st AS text) IS NULL OR p.status = :st) "
                "ORDER BY p.created_at DESC LIMIT :lim"
            ),
            {"st": status, "lim": limit},
        )
        return [dict(r._mapping) for r in rows]
