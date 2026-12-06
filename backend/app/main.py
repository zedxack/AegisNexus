import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.assistant.warm import keep_warm
from app.core.body_limit import BodyLimitMiddleware
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine
from app.services.maintenance import run_maintenance
from app.web import mount_dashboard


def _app_logging() -> None:
    """The application's own INFO lines (e.g. the assistant warm-up) next to uvicorn's: uvicorn
    configures only its own loggers, so `aegisnexus.*` INFO records were dropped."""
    log = logging.getLogger("aegisnexus")
    if not log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    _app_logging()
    settings = get_settings()
    tasks = []
    if settings.maintenance_enabled:
        tasks.append(
            asyncio.create_task(run_maintenance(get_engine(), settings), name="maintenance")
        )
    if settings.assistant_warm_watch and settings.assistant_db_password is not None:
        tasks.append(asyncio.create_task(keep_warm(settings, get_engine()), name="assistant-warm"))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await dispose_engine()


def create_app(static_dir: Path | None = None) -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    app.add_middleware(BodyLimitMiddleware)
    app.include_router(api_router)
    mount_dashboard(app, static_dir or settings.static_dir)  # after /api/v1: never shadows it

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Default handler echoes the offending input, which cannot be JSON-encoded for
        # NaN/Infinity (the response itself would crash with a 500). Drop `input`/`ctx`.
        errors = [{"type": e["type"], "loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    return app


app = create_app()
