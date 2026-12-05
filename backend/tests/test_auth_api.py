"""Stage 10a: login, sessions, CSRF, rate limit, role matrix (real DB, real cookies)."""

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from tests.api_helpers import PASSWORD, audit_rows, logged_in, login, make_user, uname

LOGIN = "/api/v1/auth/login"


async def test_login_sets_httponly_strict_cookie_and_is_audited_with_ip(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    _, username = await make_user(engine, "operator")
    r = await api.post(LOGIN, json={"username": username, "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["username"] == username and body["role"] == "operator" and body["csrf_token"]
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("aegis_session=")
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
    assert "Secure" not in cookie  # SESSION_COOKIE_SECURE defaults to false (HTTP on localhost)
    token = cookie.split("=", 1)[1].split(";", 1)[0]
    async with engine.connect() as conn:  # only the hash is stored, never the token
        stored = (await conn.execute(text("SELECT token_hash FROM user_sessions"))).scalars().all()
    assert stored and token not in stored
    ok = await audit_rows(engine, "auth.login_ok", actor_id=username)
    assert len(ok) == 1 and ok[0].actor_type == "user" and ok[0].ip is not None
    me = await api.get("/api/v1/auth/me")
    assert me.json() == body


async def test_passwords_are_argon2id_hashed(engine: AsyncEngine) -> None:
    _, username = await make_user(engine)
    async with engine.connect() as conn:
        h = await conn.scalar(text("SELECT password_hash FROM users WHERE username = :u"),
                              {"u": username})  # fmt: skip
    assert h.startswith("$argon2id$") and PASSWORD not in h


async def test_bad_logins_are_indistinguishable_and_audited(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    _, username = await make_user(engine)
    ghost = uname("ghost")
    wrong = await api.post(LOGIN, json={"username": username, "password": "x" * 14})
    unknown = await api.post(LOGIN, json={"username": ghost, "password": "x" * 14})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert "set-cookie" not in wrong.headers
    reasons = {
        u: (await audit_rows(engine, "auth.login_failed", actor_id=u))[0].details["reason"]
        for u in (username, ghost)
    }
    assert reasons == {username: "bad_password", ghost: "unknown_user"}  # internal detail only


async def test_login_rate_limit_blocks_even_the_right_password(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    _, username = await make_user(engine)
    _, other = await make_user(engine)
    limit = get_settings().login_max_failures_per_user
    for _ in range(limit):
        assert (
            await api.post(LOGIN, json={"username": username, "password": "no"})
        ).status_code == 401
    blocked = await api.post(LOGIN, json={"username": username, "password": PASSWORD})
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["retry-after"]) <= get_settings().login_window_seconds + 1
    assert "set-cookie" not in blocked.headers
    assert len(await audit_rows(engine, "auth.login_blocked", actor_id=username)) == 1
    async with engine.connect() as conn:  # a blocked attempt creates no session
        n = await conn.scalar(
            text(
                "SELECT count(*) FROM user_sessions s JOIN users u ON "
                "u.id = s.user_id WHERE u.username = :u"
            ),
            {"u": username},
        )
    assert n == 0
    # another user from the same IP is not locked out by the per-user limit
    assert (
        await api.post(LOGIN, json={"username": other, "password": PASSWORD})
    ).status_code == 200


async def test_login_rate_limit_per_ip(
    engine: AsyncEngine, api: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOGIN_MAX_FAILURES_PER_IP", "3")
    get_settings.cache_clear()
    try:
        _, good = await make_user(engine)
        for _ in range(3):  # three DIFFERENT usernames: only the per-IP counter can trip
            await api.post(LOGIN, json={"username": uname("x"), "password": "no"})
        r = await api.post(LOGIN, json={"username": good, "password": PASSWORD})
        assert r.status_code == 429
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def test_disabled_user_cannot_log_in_and_existing_session_dies(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    uid, username = await make_user(engine, "operator")
    await login(api, username)
    assert (await api.get("/api/v1/auth/me")).status_code == 200
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE users SET is_active = false WHERE id = :i"), {"i": uid})
    assert (await api.get("/api/v1/auth/me")).status_code == 401  # next request, no TTL wait
    assert (
        await api.post(LOGIN, json={"username": username, "password": PASSWORD})
    ).status_code == 401
    assert (await audit_rows(engine, "auth.login_failed", actor_id=username))[0].details == {
        "reason": "disabled"
    }


async def test_role_change_applies_to_the_live_session(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    uid, username = await make_user(engine, "viewer")
    me = await login(api, username)
    h = {"X-CSRF-Token": me["csrf_token"]}
    nil = "00000000-0000-0000-0000-000000000000"
    assert (await api.post(f"/api/v1/actions/{nil}/approve", headers=h)).status_code == 403
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE users SET role = 'operator' WHERE id = :i"), {"i": uid})
    assert (
        await api.post(f"/api/v1/actions/{nil}/approve", headers=h)
    ).status_code == 404  # passed the gate


async def test_expired_session_is_rejected(engine: AsyncEngine, api: AsyncClient) -> None:
    _, username = await make_user(engine)
    await login(api, username)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE user_sessions SET expires_at = now() - interval '1 second'")
        )
    assert (await api.get("/api/v1/auth/me")).status_code == 401


async def test_logout_ends_the_session_and_is_audited(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    username, h = await logged_in(engine, api, "viewer")
    assert (await api.post("/api/v1/auth/logout")).status_code == 403  # CSRF applies to logout too
    assert (await api.post("/api/v1/auth/logout", headers=h)).status_code == 204
    assert (await api.get("/api/v1/auth/me")).status_code == 401
    assert len(await audit_rows(engine, "auth.logout", actor_id=username)) == 1


READ_ROUTES = [
    "/api/v1/overview", "/api/v1/servers", "/api/v1/servers/web-01",
    "/api/v1/servers/web-01/series?metric=cpu.percent", "/api/v1/incidents",
    "/api/v1/incidents/00000000-0000-0000-0000-000000000000", "/api/v1/actions",
    "/api/v1/actions/00000000-0000-0000-0000-000000000000", "/api/v1/playbooks",
    "/api/v1/protections", "/api/v1/experiments", "/api/v1/experiments/x", "/api/v1/stream",
    "/api/v1/auth/me",
]  # fmt: skip


@pytest.mark.parametrize("path", READ_ROUTES)
async def test_every_read_route_requires_a_session(api: AsyncClient, path: str) -> None:
    assert (await api.get(path)).status_code == 401


# --------------------------------------------------------------------------------- CSRF


async def test_state_change_needs_the_csrf_token(engine: AsyncEngine, api: AsyncClient) -> None:
    _, h = await logged_in(engine, api, "admin")
    url = "/api/v1/autoremediation"
    assert (await api.put(url, json={"enabled": True})).status_code == 403  # no header
    bad = await api.put(url, json={"enabled": True}, headers={"X-CSRF-Token": "x" * 43})
    assert bad.status_code == 403
    # the cookie alone (what a forged cross-site form would carry) never works; the header does
    assert (await api.put(url, json={"enabled": True}, headers=h)).status_code == 200


async def test_csrf_token_of_another_session_is_rejected(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    _, other = await logged_in(engine, api, "admin")
    api.cookies.clear()
    _, mine = await logged_in(engine, api, "admin")
    r = await api.put("/api/v1/autoremediation", json={"enabled": True}, headers=other)
    assert r.status_code == 403 and mine != other


async def test_foreign_origin_is_rejected_for_writes_and_login(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    _, username = await make_user(engine, "admin")
    evil = {"Origin": "https://evil.example"}
    r = await api.post(LOGIN, json={"username": username, "password": PASSWORD}, headers=evil)
    assert r.status_code == 403
    me = await login(api, username)
    h = {"X-CSRF-Token": me["csrf_token"]}
    assert (
        await api.put("/api/v1/autoremediation", json={"enabled": True}, headers=h | evil)
    ).status_code == 403
    same = {"Origin": "http://test"}  # base_url host: what a same-origin page sends
    assert (
        await api.put("/api/v1/autoremediation", json={"enabled": True}, headers=h | same)
    ).status_code == 200


# ----------------------------------------------------------------------- role matrix

NIL = "00000000-0000-0000-0000-000000000000"
# (method, path, body, minimum role). 404 = the role gate passed, the object does not exist.
WRITES = [
    ("POST", f"/api/v1/actions/{NIL}/approve", None, "operator"),
    ("POST", f"/api/v1/actions/{NIL}/reject", None, "operator"),
    ("POST", f"/api/v1/actions/{NIL}/watch", None, "operator"),
    ("PUT", "/api/v1/autoremediation", {"enabled": True}, "admin"),
]
RANK = {"viewer": 1, "operator": 2, "admin": 3}


@pytest.mark.parametrize("role", ["viewer", "operator", "admin"])
@pytest.mark.parametrize(("method", "path", "body", "minimum"), WRITES)
async def test_role_matrix_for_writes(
    engine: AsyncEngine, api: AsyncClient, role: str, method: str, path: str,
    body: dict[str, bool] | None, minimum: str,
) -> None:  # fmt: skip
    _, h = await logged_in(engine, api, role)
    r = await api.request(method, path, json=body, headers=h)
    if RANK[role] < RANK[minimum]:
        assert r.status_code == 403, (role, path)
    else:
        assert r.status_code in (200, 404), (role, path, r.text)


@pytest.mark.parametrize("role", ["viewer", "operator", "admin"])
async def test_every_role_can_read(engine: AsyncEngine, api: AsyncClient, role: str) -> None:
    await logged_in(engine, api, role)
    for path in ("/api/v1/overview", "/api/v1/servers", "/api/v1/incidents", "/api/v1/actions",
                 "/api/v1/playbooks", "/api/v1/protections", "/api/v1/experiments"):  # fmt: skip
        assert (await api.get(path)).status_code == 200, path


async def test_parallel_guesses_cannot_outrun_the_login_throttle(
    engine: AsyncEngine, api: AsyncClient
) -> None:
    """30 simultaneous wrong passwords for one user: only `limit` of them may be evaluated."""
    import asyncio

    _, username = await make_user(engine)
    limit = get_settings().login_max_failures_per_user
    rs = await asyncio.gather(
        *(
            api.post(LOGIN, json={"username": username, "password": f"guess-{i}-xxxx"})
            for i in range(30)
        )
    )
    codes = sorted(r.status_code for r in rs)
    assert codes.count(401) == limit and codes.count(429) == 30 - limit
    assert len(await audit_rows(engine, "auth.login_failed", actor_id=username)) == limit
    # and the correct password is refused too while the lock holds
    assert (
        await api.post(LOGIN, json={"username": username, "password": PASSWORD})
    ).status_code == 429


async def test_login_purges_expired_sessions(engine: AsyncEngine, api: AsyncClient) -> None:
    uid, username = await make_user(engine)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO user_sessions (user_id, token_hash, csrf_token, expires_at) "
                "VALUES (:u, 'stale', 'c', now() - interval '1 day')"
            ),
            {"u": uid},
        )
    await login(api, username)
    async with engine.connect() as conn:
        n = await conn.scalar(text("SELECT count(*) FROM user_sessions WHERE token_hash = 'stale'"))
    assert n == 0
