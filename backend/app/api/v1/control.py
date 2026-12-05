"""Write API (ADR 0010): L3 decisions through the SAME code path as Telegram/CLI, and the kill
switch. Every change is audited; CSRF/role are enforced by the dependencies."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.audit import audit_event
from app.auth.deps import Admin, Engine, Operator, client_ip, utcnow
from app.auth.sessions import Principal
from app.core.config import get_settings
from app.responder.approvals import Decision, decide
from app.services.runtime import (
    autoremediation_enabled,
    db_autoremediation_enabled,
    set_db_autoremediation,
)

router = APIRouter(tags=["control"])


class DecisionResult(BaseModel):
    ok: bool
    message: str
    status: str | None
    watch_until: str | None = None


async def _decide(
    request: Request, engine: Engine, who: Principal, action_id: UUID, verb: str
) -> DecisionResult:
    settings = get_settings()
    now = utcnow()
    ip = client_ip(request)
    watch_until = None
    async with engine.begin() as conn:
        exists = await conn.scalar(text("SELECT 1 FROM actions WHERE id = :i"), {"i": action_id})
        if exists is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such action")
        decision = await decide(
            conn, settings, now, action_id, approve=verb == "approve",
            actor_type="user", actor_id=who.username, user_id=who.user_id,
        )  # fmt: skip
        if verb == "watch" and decision.ok:
            watch_until = await _start_watch(
                conn, settings.watch_only_seconds, now, action_id, who, ip
            )
        await audit_event(
            conn, now, actor_id=who.username, action="api.action_decision",
            entity_type="action", entity_id=action_id, ip=ip,
            details={"verb": verb, "ok": decision.ok, "status": decision.status,
                     "message": decision.message, "role": who.role},
        )  # fmt: skip
    if not decision.ok:
        # Refused by the shared rules (already decided, expired, kill switch, ...): nothing ran.
        raise HTTPException(status.HTTP_409_CONFLICT, _detail(decision))
    return DecisionResult(
        ok=True, message=decision.message, status=decision.status,
        watch_until=watch_until.isoformat() if watch_until else None,
    )  # fmt: skip


def _detail(d: Decision) -> dict[str, str | None]:
    return {"message": d.message, "status": d.status}


async def _start_watch(
    conn: AsyncConnection,
    seconds: int,
    now: datetime,
    action_id: UUID,
    who: Principal,
    ip: str | None,
) -> datetime | None:
    """ "Watch only": the action was just rejected through decide(); additionally pause new
    auto-actions for the server's open incident for `seconds`."""
    rows = (
        await conn.execute(
            text(
                "UPDATE incidents SET watch_until = CAST(:now AS timestamptz) "
                "+ make_interval(secs => :sec), updated_at = :now "
                "WHERE status IN ('open', 'acknowledged', 'mitigating') AND id = ("
                "SELECT COALESCE(incident_id, (SELECT i.id FROM incidents i WHERE i.server_id = "
                "x.server_id AND i.status IN ('open', 'acknowledged', 'mitigating'))) "
                "FROM actions x WHERE x.id = :a) RETURNING id, watch_until"
            ),
            {"now": now, "sec": seconds, "a": action_id},
        )
    ).all()
    await conn.execute(
        text("UPDATE actions SET reason = 'rejected by operator: watch only' WHERE id = :a"),
        {"a": action_id},
    )
    for row in rows:
        await audit_event(
            conn, now, actor_id=who.username, action="incident.watch_only",
            entity_type="incident", entity_id=row.id, ip=ip,
            details={"action_id": str(action_id), "watch_until": row.watch_until.isoformat()},
        )  # fmt: skip
    if not rows:
        return None
    result: datetime = rows[0].watch_until
    return result


@router.post("/actions/{action_id}/approve", response_model=DecisionResult)
async def approve(
    action_id: UUID, request: Request, engine: Engine, who: Operator
) -> DecisionResult:
    return await _decide(request, engine, who, action_id, "approve")


@router.post("/actions/{action_id}/reject", response_model=DecisionResult)
async def reject(
    action_id: UUID, request: Request, engine: Engine, who: Operator
) -> DecisionResult:
    return await _decide(request, engine, who, action_id, "reject")


@router.post("/actions/{action_id}/watch", response_model=DecisionResult)
async def watch(action_id: UUID, request: Request, engine: Engine, who: Operator) -> DecisionResult:
    return await _decide(request, engine, who, action_id, "watch")


class AutoremediationBody(BaseModel):
    enabled: bool


class AutoremediationState(BaseModel):
    env_enabled: bool
    db_enabled: bool
    effective: bool


@router.put("/autoremediation", response_model=AutoremediationState)
async def set_autoremediation(
    body: AutoremediationBody, request: Request, engine: Engine, who: Admin
) -> AutoremediationState:
    """Fail-safe precedence (ADR 0010 s.7): the web may switch auto-remediation OFF at any time,
    but may never switch it ON while the operator's env says false."""
    settings = get_settings()
    now = utcnow()
    ip = client_ip(request)
    refused = body.enabled and not settings.autoremediation_enabled
    async with engine.begin() as conn:
        before = await db_autoremediation_enabled(conn)
        if refused:  # nothing changes; the attempt itself is the audit record
            await audit_event(
                conn, now, actor_id=who.username, action="autoremediation.set_refused",
                entity_type="runtime_setting", entity_id="autoremediation_enabled", ip=ip,
                details={"requested": True, "reason": "env_disabled", "db_enabled": before,
                         "env_enabled": False},
            )  # fmt: skip
        else:
            await set_db_autoremediation(conn, body.enabled, who.username, now)
            effective = await autoremediation_enabled(conn, settings)
            await audit_event(
                conn, now, actor_id=who.username, action="autoremediation.set",
                entity_type="runtime_setting", entity_id="autoremediation_enabled", ip=ip,
                details={"enabled": body.enabled, "previous": before,
                         "env_enabled": settings.autoremediation_enabled, "effective": effective},
            )  # fmt: skip
    if refused:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "message": "AUTOREMEDIATION_ENABLED=false in the server environment; it cannot "
                "be switched on from the web (change the env and restart the responder)",
                "env_enabled": False,
                "db_enabled": before,
                "effective": False,
            },
        )
    return AutoremediationState(
        env_enabled=settings.autoremediation_enabled, db_enabled=body.enabled, effective=effective
    )
