"""Stage 10a: `users add|list|set-role|disable` (real DB; password through stdin)."""

import io

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.api_helpers import PASSWORD, audit_rows, login, uname
from tests.test_cli import run_cli


def stdin(monkeypatch: pytest.MonkeyPatch, password: str) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))


async def test_users_add_hashes_the_password_and_the_user_can_log_in(
    engine: AsyncEngine, api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    name = uname("cli")
    stdin(monkeypatch, PASSWORD)
    assert (
        await run_cli(
            "users", "add", "--username", name.upper(), "--role", "operator", "--password-stdin"
        )
        == 0
    )
    assert f"user created: {name} (operator)" in capsys.readouterr().out  # normalised to lower case
    async with engine.connect() as conn:
        h = await conn.scalar(
            text("SELECT password_hash FROM users WHERE username = :u"), {"u": name}
        )
    assert h.startswith("$argon2id$") and PASSWORD not in h
    assert (await login(api, name))["role"] == "operator"
    assert len(await audit_rows(engine, "user.created", entity_type="user")) >= 1
    stdin(monkeypatch, PASSWORD)  # duplicate
    assert (
        await run_cli("users", "add", "--username", name, "--role", "viewer", "--password-stdin")
        == 2
    )


async def test_users_add_rejects_a_short_password_and_a_bad_role(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stdin(monkeypatch, "short")
    assert (
        await run_cli("users", "add", "--username", uname(), "--role", "admin", "--password-stdin")
        == 4
    )
    assert "at least 12" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # argparse: not one of admin / operator / viewer
        await run_cli("users", "add", "--username", "x", "--role", "root")
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM users")) == 0


async def test_users_list_set_role_and_disable_end_the_session(
    engine: AsyncEngine, api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    name = uname("cli")
    stdin(monkeypatch, PASSWORD)
    await run_cli("users", "add", "--username", name, "--role", "viewer", "--password-stdin")
    await login(api, name)
    assert await run_cli("users", "set-role", "--username", name, "--role", "admin") == 0
    assert (await api.get("/api/v1/auth/me")).json()["role"] == "admin"  # live session, new role
    capsys.readouterr()
    assert await run_cli("users", "list") == 0
    assert any(
        ln.split()[:3] == [name, "admin", "yes"] for ln in capsys.readouterr().out.splitlines()
    )
    assert await run_cli("users", "disable", "--username", name) == 0
    assert "1 session(s) ended" in capsys.readouterr().out
    assert (await api.get("/api/v1/auth/me")).status_code == 401
    assert await run_cli("users", "set-role", "--username", "ghost", "--role", "admin") == 3
    assert await run_cli("users", "disable", "--username", "ghost") == 3
    changed = await audit_rows(engine, "user.role_changed")
    assert changed[-1].details == {"username": name, "from": "viewer", "to": "admin"}
