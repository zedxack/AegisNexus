"""Login / logout / me (ADR 0010). Every login attempt and logout is audited."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.auth.audit import audit_event
from app.auth.deps import Engine, Viewer, check_origin, client_ip, get_principal, utcnow
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.ratelimit import login_retry_after
from app.auth.sessions import Principal, create_session, delete_session
from app.core.config import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Me(BaseModel):
    username: str
    role: str
    csrf_token: str


@router.post("/login", response_model=Me)
async def login(body: LoginRequest, request: Request, response: Response, engine: Engine) -> Me:
    settings = get_settings()
    check_origin(request, settings)  # login CSRF
    now = utcnow()
    ip = client_ip(request)
    username = body.username.strip().lower()
    blocked: int | None = None
    me: Me | None = None
    async with engine.begin() as conn:
        # One login attempt per username at a time: without this, N parallel guesses all read
        # "0 failures" before any of them records its own (the throttle only held sequentially).
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"login:{username}"}
        )
        blocked = await login_retry_after(conn, settings, now, username, ip)
        if blocked is not None:
            await audit_event(conn, now, actor_id=username, action="auth.login_blocked", ip=ip,
                              details={"retry_after": blocked})  # fmt: skip
        else:
            user = (
                await conn.execute(
                    text(
                        "SELECT id, username, role, password_hash, is_active FROM users "
                        "WHERE username = :u"
                    ),
                    {"u": username},
                )
            ).first()
            ok = await asyncio.to_thread(  # argon2 is CPU-bound: keep the event loop (SSE) free
                verify_password, user.password_hash if user else None, body.password
            )
            if user is None or not ok or not user.is_active:
                reason = "unknown_user" if user is None else "disabled" if ok else "bad_password"
                await audit_event(conn, now, actor_id=username, action="auth.login_failed",
                                  ip=ip, details={"reason": reason})  # fmt: skip
            else:
                if needs_rehash(user.password_hash):
                    await conn.execute(
                        text("UPDATE users SET password_hash = :h WHERE id = :i"),
                        {"h": hash_password(body.password), "i": user.id},
                    )
                await conn.execute(text("DELETE FROM user_sessions WHERE expires_at < :now"),
                                   {"now": now})  # fmt: skip
                token, csrf = await create_session(
                    conn, user.id, now, settings.session_ttl_seconds, ip
                )
                await audit_event(conn, now, actor_id=user.username, action="auth.login_ok",
                                  entity_type="user", entity_id=user.id, ip=ip)  # fmt: skip
                response.set_cookie(
                    settings.session_cookie_name, token, max_age=settings.session_ttl_seconds,
                    httponly=True, samesite="strict", secure=settings.session_cookie_secure,
                    path="/",
                )  # fmt: skip
                me = Me(username=user.username, role=user.role, csrf_token=csrf)
    if blocked is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "too many failed logins",
            headers={"Retry-After": str(blocked)},
        )  # fmt: skip
    if me is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid username or password")
    return me


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    engine: Engine,
    principal: Annotated[Principal, Depends(get_principal)],
) -> Response:
    async with engine.begin() as conn:
        await delete_session(conn, principal.session_id)
        await audit_event(conn, utcnow(), actor_id=principal.username, action="auth.logout",
                          entity_type="user", entity_id=principal.user_id,
                          ip=client_ip(request))  # fmt: skip
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(get_settings().session_cookie_name, path="/")
    return response


@router.get("/me", response_model=Me)
async def me(principal: Viewer) -> Me:
    return Me(username=principal.username, role=principal.role, csrf_token=principal.csrf_token)
