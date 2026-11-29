import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.models.metric import MetricSample
from app.schemas.ingest import IngestRequest, IngestResponse

router = APIRouter(prefix="/ingest", tags=["ingest"])

MAX_FUTURE = timedelta(seconds=120)
MAX_AGE = timedelta(hours=24)
SKEW_WARNING_SECONDS = 30.0


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "invalid or missing agent token",
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post("/metrics", response_model=IngestResponse)
async def ingest_metrics(
    body: IngestRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> IngestResponse:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized()
    token_hash = hash_token(token.strip())

    now = datetime.now(UTC)
    skew = (now - body.sent_at).total_seconds()

    async with session.begin():
        row = (
            await session.execute(
                text(
                    "SELECT id, hostname, agent_token_hash, is_active, status "
                    "FROM servers WHERE agent_token_hash = :h FOR UPDATE"
                ),
                {"h": token_hash},
            )
        ).first()
        if row is None or not hmac.compare_digest(row.agent_token_hash, token_hash):
            raise _unauthorized()
        if not row.is_active:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "server is deactivated")
        if row.hostname != body.hostname:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "hostname does not match token")

        bad = [
            i for i, s in enumerate(body.samples) if s.ts > now + MAX_FUTURE or s.ts < now - MAX_AGE
        ]
        if bad:
            raise HTTPException(
                422,
                {
                    "error": "timestamp_out_of_range",
                    "message": "sample ts must be within [now-24h, now+120s]; batch rejected",
                    "rejected_samples": len(bad),
                    "first_index": bad[0],
                    "skew_seconds": skew,
                },
            )

        accepted = 0
        if body.samples:
            stmt = (
                insert(MetricSample)
                .values(
                    [
                        {
                            "server_id": row.id,
                            "ts": s.ts,
                            "metric": s.metric,
                            "label": s.label,
                            "value": s.value,
                        }
                        for s in body.samples
                    ]
                )
                .on_conflict_do_nothing()
                .returning(MetricSample.metric)
            )
            accepted = len((await session.execute(stmt)).all())

        await session.execute(
            text(
                "UPDATE servers SET last_seen_at = now(), updated_at = now(), "
                "agent_version = :v, "
                "status = CASE WHEN status = 'maintenance' THEN status ELSE 'online' END "
                "WHERE id = :id"
            ),
            {"v": body.agent_version, "id": row.id},
        )
        if row.status == "offline":
            await session.execute(
                text(
                    "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, "
                    "entity_id, details) VALUES ('system', 'ingest', 'server.online', "
                    "'server', :id, jsonb_build_object('hostname', CAST(:h AS text)))"
                ),
                {"id": str(row.id), "h": row.hostname},
            )

    return IngestResponse(
        accepted=accepted,
        duplicates=len(body.samples) - accepted,
        skew_seconds=skew,
        skew_warning=abs(skew) > SKEW_WARNING_SECONDS,
    )
