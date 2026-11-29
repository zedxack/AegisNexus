"""Command channel (ADR 0005) against the real test database, through the real HTTP app."""

import asyncio
import json
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import cli
from app.db.session import dispose_engine
from app.services.command_types import CommandValidationError, validate_command
from app.services.commands import create_command, truncate_utf8
from app.services.maintenance import run_expire_commands
from tests.helpers import enroll

POLL = "/api/v1/agent/commands/poll"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def queue(
    engine: AsyncEngine,
    hostname: str = "web-01",
    type_: str = "diagnostics.collect",
    params: dict | None = None,
    **kw: object,
) -> UUID:
    async with engine.begin() as conn:
        cmd = await create_command(
            conn,
            hostname=hostname,
            type_=type_,
            params=params or {},
            dry_run=bool(kw.get("dry_run", False)),
            created_by="test",
            expires_in_seconds=300,
        )
    return cmd.id


async def row(engine: AsyncEngine, cid: UUID) -> dict:
    async with engine.connect() as conn:
        r = (await conn.execute(text("SELECT * FROM commands WHERE id = :i"), {"i": cid})).one()
    return dict(r._mapping)


async def audit_actions(engine: AsyncEngine, cid: UUID) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT action FROM audit_logs WHERE entity_type='command' AND entity_id=:i "
                 "ORDER BY id"),
            {"i": str(cid)},
        )  # fmt: skip
        return [r[0] for r in rows]


async def setup_two(engine: AsyncEngine) -> tuple[str, str]:
    async with engine.begin() as conn:
        return await enroll(conn, "web-01"), await enroll(conn, "db-01")


async def result(
    client: httpx.AsyncClient, token: str, cid: UUID, **body: object
) -> httpx.Response:
    payload = {"status": "succeeded", "exit_code": 0, "output": "ok"} | body
    return await client.post(
        f"/api/v1/agent/commands/{cid}/result", json=payload, headers=auth(token)
    )


# ------------------------------------------------------------------ poll / lease


async def test_poll_with_nothing_queued_returns_null(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    r = await client.post(POLL, headers=auth(token))
    assert r.status_code == 200 and r.json() == {"command": None}


async def test_poll_leases_command_with_lease_timeout_plus_30s(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine, type_="service.restart", params={"service": "nginx"})
    cmd = (await client.post(POLL, headers=auth(token))).json()["command"]
    assert cmd["id"] == str(cid) and cmd["type"] == "service.restart"
    assert cmd["params"] == {"service": "nginx"} and cmd["timeout_seconds"] == 90
    r = await row(engine, cid)
    assert r["status"] == "dispatched"
    assert (r["lease_until"] - r["dispatched_at"]).total_seconds() == pytest.approx(120, abs=1)
    assert await audit_actions(engine, cid) == ["command.created", "command.dispatched"]


async def test_concurrent_polls_never_get_the_same_command(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    ids = {await queue(engine) for _ in range(3)}
    responses = await asyncio.gather(*(client.post(POLL, headers=auth(token)) for _ in range(12)))
    got = [r.json()["command"]["id"] for r in responses if r.json()["command"]]
    assert len(got) == 1 and len(set(got)) == 1  # one at a time, and never the same one twice
    assert UUID(got[0]) in ids
    async with engine.connect() as conn:
        n = await conn.scalar(text("SELECT count(*) FROM commands WHERE status='dispatched'"))
    assert n == 1


async def test_second_command_waits_until_first_has_a_result(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    first = await queue(engine)
    second = await queue(engine)
    assert (await client.post(POLL, headers=auth(token))).json()["command"]["id"] == str(first)
    assert (await client.post(POLL, headers=auth(token))).json() == {"command": None}
    assert (await result(client, token, first)).status_code == 200
    assert (await client.post(POLL, headers=auth(token))).json()["command"]["id"] == str(second)


async def test_servers_are_isolated(engine: AsyncEngine, client: httpx.AsyncClient) -> None:
    web_token, db_token = await setup_two(engine)
    cid = await queue(engine, "web-01")
    # The other server sees nothing ...
    assert (await client.post(POLL, headers=auth(db_token))).json() == {"command": None}
    assert (await row(engine, cid))["status"] == "queued"
    # ... and cannot answer it either (404: existence is not revealed).
    assert (await client.post(POLL, headers=auth(web_token))).json()["command"]["id"] == str(cid)
    r = await result(client, db_token, cid, output="forged")
    assert r.status_code == 404
    done = await row(engine, cid)
    assert done["status"] == "dispatched" and done["output"] is None


# ------------------------------------------------------------------ expiry / timeout


async def test_queued_command_past_expiry_is_expired_and_never_dispatched(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE commands SET expires_at = now() - interval '1 second'"))
    # Even before the maintenance loop looks, the poll itself must not hand it out.
    assert (await client.post(POLL, headers=auth(token))).json() == {"command": None}
    r = await row(engine, cid)
    assert r["status"] == "expired" and r["dispatched_at"] is None
    assert await audit_actions(engine, cid) == ["command.created", "command.expired"]


async def test_maintenance_expires_and_times_out(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    stale = await queue(engine, "db-01")  # db-01 never polls: only maintenance can expire it
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE commands SET expires_at = now() - interval '1 second'"))
    leased = await queue(engine)
    assert (await client.post(POLL, headers=auth(token))).json()["command"]["id"] == str(leased)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE commands SET lease_until = now() - interval '1 second' WHERE id = :i"),
            {"i": leased},
        )
    assert await run_expire_commands(engine) == {"expired": 1, "timed_out": 1}
    assert (await row(engine, stale))["status"] == "expired"
    assert (await row(engine, leased))["status"] == "timed_out"
    assert (await audit_actions(engine, leased))[-1] == "command.timed_out"
    assert await run_expire_commands(engine) is None  # idempotent


async def test_timed_out_command_is_never_redispatched_and_late_result_is_recorded(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    assert (await client.post(POLL, headers=auth(token))).json()["command"]["id"] == str(cid)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE commands SET lease_until = now() - interval '1 second'"))

    for _ in range(3):  # at-most-once: polls never bring it back
        assert (await client.post(POLL, headers=auth(token))).json() == {"command": None}
    assert (await row(engine, cid))["status"] == "timed_out"

    late = await result(client, token, cid, output="finished late", exit_code=0)
    assert late.status_code == 200
    assert late.json() == {"recorded": True, "status": "timed_out", "late": True}
    r = await row(engine, cid)
    assert r["status"] == "timed_out" and r["late_result"] is True
    assert r["output"] == "finished late" and r["result_received_at"] is not None
    assert await audit_actions(engine, cid) == [
        "command.created",
        "command.dispatched",
        "command.timed_out",
        "command.late_result",
    ]
    assert (await client.post(POLL, headers=auth(token))).json() == {"command": None}


async def test_result_after_lease_is_late_even_if_maintenance_has_not_run(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    await client.post(POLL, headers=auth(token))
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE commands SET lease_until = now() - interval '1 second'"))
    r = await result(client, token, cid)  # status is still 'dispatched' in the table here
    assert r.json()["late"] is True and (await row(engine, cid))["status"] == "timed_out"


# ------------------------------------------------------------------ results


async def test_result_is_recorded_once_and_idempotent(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    await client.post(POLL, headers=auth(token))
    body = {
        "status": "failed",
        "exit_code": 1,
        "output": "first",
        "error": "boom",
        "started_at": "2026-11-29T10:00:00Z",
        "finished_at": "2026-11-29T10:00:02Z",
    }
    r1 = await result(client, token, cid, **body)
    assert r1.status_code == 200 and r1.json() == {
        "recorded": True,
        "status": "failed",
        "late": False,
    }
    r2 = await result(client, token, cid, status="succeeded", exit_code=0, output="second")
    assert r2.status_code == 200 and r2.json()["recorded"] is False
    assert r2.json()["status"] == "failed"
    done = await row(engine, cid)
    assert done["status"] == "failed" and done["output"] == "first" and done["exit_code"] == 1
    assert done["error"] == "boom" and done["late_result"] is False
    assert (done["finished_at"] - done["started_at"]).total_seconds() == 2
    assert await audit_actions(engine, cid) == [
        "command.created",
        "command.dispatched",
        "command.result",
    ]


async def test_result_for_undispatched_command_is_409_and_unknown_is_404(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)  # still queued
    assert (await result(client, token, cid)).status_code == 409
    assert (await row(engine, cid))["status"] == "queued"
    assert (await result(client, token, UUID(int=1))).status_code == 404


async def test_bad_result_status_is_422(engine: AsyncEngine, client: httpx.AsyncClient) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    await client.post(POLL, headers=auth(token))
    assert (await result(client, token, cid, status="timed_out")).status_code == 422
    assert (await result(client, token, cid, status="queued")).status_code == 422


async def test_output_is_truncated_to_8_kib_on_a_character_boundary(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    await client.post(POLL, headers=auth(token))
    assert (await result(client, token, cid, output="é" * 20_000)).status_code == 200
    out = (await row(engine, cid))["output"]
    assert len(out.encode()) <= 8192 and out.endswith("[truncated]")


def test_truncate_utf8_unit() -> None:
    assert truncate_utf8("short") == "short" and truncate_utf8(None) is None
    assert truncate_utf8("a\x00b") == "ab"
    assert len((truncate_utf8("日" * 5000) or "").encode()) <= 8192


# ------------------------------------------------------------------ auth


async def test_auth_is_required_everywhere(engine: AsyncEngine, client: httpx.AsyncClient) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    assert (await client.post(POLL)).status_code == 401
    assert (await client.post(POLL, headers=auth("nope"))).status_code == 401
    assert (await client.post(POLL, headers={"Authorization": "Basic abc"})).status_code == 401
    r = await client.post(f"/api/v1/agent/commands/{cid}/result", json={"status": "succeeded"})
    assert r.status_code == 401
    assert (await row(engine, cid))["status"] == "queued"
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE servers SET is_active = false"))
    assert (await client.post(POLL, headers=auth(token))).status_code == 403
    assert (await row(engine, cid))["status"] == "queued"


# ------------------------------------------------------------------ registry / creation


def test_registry_accepts_valid_and_normalizes() -> None:
    _, p = validate_command("disk.cleanup", {"path": "/data", "older_than_minutes": 60})
    assert p == {"path": "/data", "older_than_minutes": 60, "glob": "*"}
    assert validate_command("process.kill_top", {"by": "cpu"})[1] == {"by": "cpu"}
    # Traversal is the AGENT's decision (second layer): the backend lets it through.
    validate_command("disk.cleanup", {"path": "/data/../etc", "older_than_minutes": 1})


@pytest.mark.parametrize(
    ("type_", "params"),
    [
        ("shell.exec", {"cmd": "id"}),  # unknown type
        ("diagnostics.collect", {"x": 1}),  # extra field
        ("service.restart", {}),  # missing
        ("service.restart", {"service": "nginx; reboot"}),  # not a service name
        ("disk.cleanup", {"path": "relative", "older_than_minutes": 1}),
        ("disk.cleanup", {"path": "/data", "older_than_minutes": -1}),
        ("disk.cleanup", {"path": "/data", "older_than_minutes": 1, "glob": "../*"}),
        ("process.kill_top", {"by": "pid"}),
    ],
)
async def test_invalid_commands_are_rejected_and_nothing_is_stored(
    engine: AsyncEngine, type_: str, params: dict
) -> None:
    async with engine.begin() as conn:
        await enroll(conn, "web-01")
    with pytest.raises(CommandValidationError):
        await queue(engine, type_=type_, params=params)
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM commands")) == 0


async def test_db_constraints_reject_bad_rows(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await enroll(conn, "web-01")
    cid = await queue(engine)
    for sql in (
        "UPDATE commands SET status = 'bogus'",
        "UPDATE commands SET output = repeat('x', 9000)",
        "UPDATE commands SET status = 'dispatched'",  # no lease_until
    ):
        with pytest.raises(Exception, match="ck_commands"):
            async with engine.begin() as conn:
                await conn.execute(text(sql))
    assert (await row(engine, cid))["status"] == "queued"


# ------------------------------------------------------------------ CLI


async def run_cli(*argv: str) -> int:
    try:
        return await cli._run(list(argv))
    finally:
        await dispose_engine()


async def test_cli_send_list_show(engine: AsyncEngine, capsys: pytest.CaptureFixture[str]) -> None:
    async with engine.begin() as conn:
        await enroll(conn, "web-01")
    code = await run_cli(
        "commands", "send", "--hostname", "web-01", "--type", "service.restart",
        "--params", json.dumps({"service": "nginx"}), "--dry-run",
    )  # fmt: skip
    assert code == 0
    out = capsys.readouterr().out
    assert "command queued:" in out and "dry_run=True" in out
    cid = UUID(out.split("command queued:")[1].split()[0])

    assert await run_cli("commands", "list", "--hostname", "web-01") == 0
    listing = capsys.readouterr().out
    assert "service.restart" in listing and "queued" in listing

    assert await run_cli("commands", "show", str(cid)[-8:]) == 0
    shown = capsys.readouterr().out
    assert '{"service": "nginx"}' in shown and "command.created" in shown
    assert (await row(engine, cid))["created_by"] == "operator-cli"


async def test_cli_rejects_invalid_input(
    engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    async with engine.begin() as conn:
        await enroll(conn, "web-01")
    base = ["commands", "send", "--hostname", "web-01"]
    assert await run_cli(*base, "--type", "rm.rf") == cli.EXIT_INVALID
    assert "unknown command type" in capsys.readouterr().err
    assert await run_cli(*base, "--type", "service.restart", "--params", "{bad") == cli.EXIT_INVALID
    assert await run_cli(*base, "--type", "service.restart", "--params", "[]") == cli.EXIT_INVALID
    assert (
        await run_cli(*base, "--type", "service.restart", "--params", '{"service":"a b"}')
        == cli.EXIT_INVALID
    )
    assert (
        await run_cli("commands", "send", "--hostname", "ghost", "--type", "diagnostics.collect")
        == cli.EXIT_NOT_FOUND
    )
    assert await run_cli("commands", "show", "deadbeef") == cli.EXIT_NOT_FOUND
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM commands")) == 0


async def test_exit_code_out_of_range_is_422_not_500(
    engine: AsyncEngine, client: httpx.AsyncClient
) -> None:
    token, _ = await setup_two(engine)
    cid = await queue(engine)
    await client.post(POLL, headers=auth(token))
    assert (await result(client, token, cid, exit_code=2**40)).status_code == 422
