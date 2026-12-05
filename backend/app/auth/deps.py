"""FastAPI dependencies: session -> Principal, role gates, CSRF + Origin checks (ADR 0010)."""

import hmac
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.sessions import Principal, lookup_session
from app.core.config import Settings, get_settings
from app.db.session import get_engine

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "x-csrf-token"


def utcnow() -> datetime:
    return datetime.now(UTC)


def client_ip(request: Request) -> str | None:
    """The TCP peer only: X-Forwarded-For is client-controlled and is never trusted."""
    return request.client.host if request.client else None


def check_origin(request: Request, settings: Settings) -> None:
    """A browser always sends Origin on cross-site POSTs; when present it must be ours."""
    origin = request.headers.get("origin")
    if origin is None:
        return
    allowed = {o.strip() for o in settings.allowed_origins.split(",") if o.strip()}
    if origin in allowed or urlparse(origin).netloc == request.headers.get("host"):
        return
    raise HTTPException(status.HTTP_403_FORBIDDEN, "origin not allowed")


async def get_principal(
    request: Request, engine: Annotated[AsyncEngine, Depends(get_engine)]
) -> Principal:
    settings = get_settings()
    token = request.cookies.get(settings.session_cookie_name)
    if token:
        async with engine.connect() as conn:
            principal = await lookup_session(conn, token, utcnow())
        if principal is not None:
            if request.method not in SAFE_METHODS:
                check_origin(request, settings)
                sent = request.headers.get(CSRF_HEADER, "")
                if not hmac.compare_digest(sent, principal.csrf_token):
                    raise HTTPException(status.HTTP_403_FORBIDDEN, "missing or invalid CSRF token")
            return principal
    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED, "not authenticated", headers={"WWW-Authenticate": "Cookie"}
    )


def require_role(role: str) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency: an authenticated user with at least `role` (CSRF is checked for unsafe
    methods inside get_principal, before the role, so a forged request learns nothing)."""

    async def dep(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
        if not principal.at_least(role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"requires role {role} or higher")
        return principal

    return dep


Viewer = Annotated[Principal, Depends(require_role("viewer"))]
Operator = Annotated[Principal, Depends(require_role("operator"))]
Admin = Annotated[Principal, Depends(require_role("admin"))]
Engine = Annotated[AsyncEngine, Depends(get_engine)]
