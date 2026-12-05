"""Helpers for the dashboard API tests (real database, real argon2, real cookies)."""

import secrets
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.passwords import hash_password

PASSWORD = "correct-horse-battery-staple"


def uname(prefix: str = "u") -> str:
    """Unique per test: the login throttle counts failures per username in audit_logs."""
    return f"{prefix}-{secrets.token_hex(4)}"


async def make_user(
    engine: AsyncEngine, role: str = "viewer", username: str | None = None, password: str = PASSWORD
) -> tuple[UUID, str]:
    username = username or uname(role)
    async with engine.begin() as conn:
        uid = await conn.scalar(
            text(
                "INSERT INTO users (username, password_hash, role) VALUES (:u, :h, :r) RETURNING id"
            ),
            {"u": username, "h": hash_password(password), "r": role},
        )
    assert isinstance(uid, UUID)
    return uid, username


async def login(
    client: httpx.AsyncClient, username: str, password: str = PASSWORD
) -> dict[str, Any]:
    r = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    me: dict[str, Any] = r.json()
    return me


async def logged_in(
    engine: AsyncEngine, client: httpx.AsyncClient, role: str
) -> tuple[str, dict[str, str]]:
    """Create a user of `role`, log in, return (username, headers carrying the CSRF token)."""
    _, username = await make_user(engine, role)
    me = await login(client, username)
    return username, {"X-CSRF-Token": me["csrf_token"]}


async def audit_rows(engine: AsyncEngine, action: str, **where: str) -> list[Any]:
    cond = "".join(f" AND {k} = :{k}" for k in where)
    async with engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "SELECT *, host(source_ip) AS ip FROM audit_logs "
                        f"WHERE action = :a{cond} ORDER BY id"
                    ),
                    {"a": action, **where},
                )
            ).all()
        )
