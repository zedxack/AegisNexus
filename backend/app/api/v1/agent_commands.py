"""Agent command channel (ADR 0005): the agent polls for work and posts results.

The agent authenticates with its Bearer token, exactly like ingestion; it can only ever see
and answer commands of its own server."""

import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.ingest import hash_token
from app.core.config import get_settings
from app.db.session import get_session
from app.schemas.commands import LeasedCommand, PollResponse, ResultRequest, ResultResponse
from app.services import commands as svc

router = APIRouter(prefix="/agent/commands", tags=["agent-commands"])


def _unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "invalid or missing agent token",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _authenticate(session: AsyncSession, authorization: str | None) -> tuple[UUID, str]:
    """Inside an open transaction: lock and return (server_id, hostname). The row lock
    serializes concurrent polls of one server."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized()
    token_hash = hash_token(token.strip())
    row = (
        await session.execute(
            text(
                "SELECT id, hostname, agent_token_hash, is_active FROM servers "
                "WHERE agent_token_hash = :h FOR UPDATE"
            ),
            {"h": token_hash},
        )
    ).first()
    if row is None or not hmac.compare_digest(row.agent_token_hash, token_hash):
        raise _unauthorized()
    if not row.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "server is deactivated")
    return row.id, row.hostname


@router.post("/poll", response_model=PollResponse)
async def poll(
    session: Annotated[AsyncSession, Depends(get_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> PollResponse:
    grace = get_settings().command_lease_grace_seconds
    async with session.begin():
        server_id, hostname = await _authenticate(session, authorization)
        await svc.expire_commands(session, server_id)
        row = await svc.lease_next(session, server_id, hostname, grace)
    if row is None:
        return PollResponse()
    return PollResponse(
        command=LeasedCommand(
            id=row.id,
            type=row.type,
            params=row.params,
            dry_run=row.dry_run,
            timeout_seconds=row.timeout_seconds,
            lease_until=row.lease_until,
        )
    )


@router.post("/{command_id}/result", response_model=ResultResponse)
async def post_result(
    command_id: UUID,
    body: ResultRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> ResultResponse:
    async with session.begin():
        server_id, hostname = await _authenticate(session, authorization)
        outcome = await svc.record_result(
            session,
            server_id=server_id,
            hostname=hostname,
            command_id=command_id,
            status=body.status,
            exit_code=body.exit_code,
            output=body.output,
            error=body.error,
            started_at=body.started_at,
            finished_at=body.finished_at,
        )
    if not outcome.found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such command for this server")
    if outcome.conflict:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"command is {outcome.status}: it was never dispatched"
        )
    assert outcome.status is not None
    return ResultResponse(recorded=outcome.recorded, status=outcome.status, late=outcome.late)
