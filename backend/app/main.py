import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.body_limit import BodyLimitMiddleware
from app.core.config import get_settings
from app.db.session import dispose_engine, get_engine
from app.services.maintenance import run_maintenance
from app.web import mount_dashboard


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    task = None
    if settings.maintenance_enabled:
        task = asyncio.create_task(run_maintenance(get_engine(), settings), name="maintenance")
    try:
        yield
    finally:
        if task is not None:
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
