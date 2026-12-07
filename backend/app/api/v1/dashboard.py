"""Read API for the dashboard (viewer+, ADR 0010). Everything here is GET and read-only."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import PlainTextResponse

from app.assistant import service as assistant
from app.auth.deps import Engine, Viewer, utcnow
from app.core.config import get_settings
from app.models.action import ACTION_STATUSES
from app.models.incident import INCIDENT_STATUSES
from app.services import dashboard as svc

router = APIRouter(tags=["dashboard"])
Limit = Annotated[int, Query(ge=1, le=500)]


def _404(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"no such {what}")


@router.get("/overview")
async def overview(_: Viewer, engine: Engine) -> dict[str, Any]:
    async with engine.connect() as conn:
        return await svc.overview(conn, get_settings(), utcnow())


@router.get("/assistant-status")
async def assistant_status(_: Viewer, engine: Engine) -> dict[str, Any]:
    """Name and state of the assistant. Outside `/assistant/*` on purpose: those answer 404 when
    it is off, and the dashboard still has to show the page under the configured name."""
    return await assistant.status(engine, get_settings())


@router.get("/servers")
async def servers(_: Viewer, engine: Engine) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        return await svc.list_servers(conn, utcnow())


@router.get("/servers/{hostname}")
async def server(hostname: str, _: Viewer, engine: Engine) -> dict[str, Any]:
    async with engine.connect() as conn:
        found = await svc.server_detail(conn, get_settings(), utcnow(), hostname)
    if found is None:
        raise _404("server")
    return found


@router.get("/servers/{hostname}/series")
async def server_series(
    hostname: str,
    _: Viewer,
    engine: Engine,
    metric: str,
    label: str = "",
    range: Literal["15m", "1h", "6h", "24h"] = "1h",  # noqa: A002 (public query name)
) -> dict[str, Any]:
    async with engine.connect() as conn:
        found = await svc.series(conn, get_settings(), utcnow(), hostname, metric, label, range)
    if found is None:
        raise _404("server")
    return found


@router.get("/incidents")
async def incidents(
    _: Viewer,
    engine: Engine,
    status_: Annotated[str | None, Query(alias="status")] = None,
    hostname: str | None = None,
    limit: Limit = 50,
) -> list[dict[str, Any]]:
    if status_ is not None and status_ not in INCIDENT_STATUSES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown status")
    async with engine.connect() as conn:
        return await svc.list_incidents(conn, status_, hostname, limit)


@router.get("/incidents/{incident_id}")
async def incident(incident_id: UUID, _: Viewer, engine: Engine) -> dict[str, Any]:
    async with engine.connect() as conn:
        found = await svc.incident_detail(conn, get_settings(), utcnow(), incident_id)
    if found is None:
        raise _404("incident")
    return found


@router.get("/actions")
async def actions(
    _: Viewer,
    engine: Engine,
    status_: Annotated[str | None, Query(alias="status")] = None,
    hostname: str | None = None,
    limit: Limit = 50,
) -> list[dict[str, Any]]:
    if status_ is not None and status_ not in ACTION_STATUSES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown status")
    async with engine.connect() as conn:
        return await svc.action_rows(
            conn,
            "(CAST(:st AS text) IS NULL OR x.status = :st) "
            "AND (CAST(:h AS text) IS NULL OR s.hostname = :h)",
            limit=limit, st=status_, h=hostname,
        )  # fmt: skip


@router.get("/actions/{action_id}")
async def action(action_id: UUID, _: Viewer, engine: Engine) -> dict[str, Any]:
    async with engine.connect() as conn:
        found = await svc.action_detail(conn, action_id)
    if found is None:
        raise _404("action")
    return found


@router.get("/playbooks")
async def playbooks(_: Viewer, engine: Engine) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        return await svc.list_playbooks(conn)


@router.get("/protections")
async def protections(_: Viewer, engine: Engine) -> dict[str, Any]:
    async with engine.connect() as conn:
        return await svc.protections(conn, get_settings(), utcnow())


@router.get("/experiments")
async def experiments(_: Viewer) -> list[dict[str, Any]]:
    return svc.list_experiments(get_settings())


@router.get("/experiments/{name}", response_class=PlainTextResponse)
async def experiment_summary(name: str, _: Viewer) -> str:
    found = svc.experiment_summary(get_settings(), name)
    if found is None:
        raise _404("experiment summary")
    return found
