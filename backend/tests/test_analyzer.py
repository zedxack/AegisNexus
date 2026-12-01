"""Analyzer cycle against the real database. Time is driven explicitly via `now`."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.analyzer.engine import fingerprint, run_cycle
from app.analyzer.rules import load_rules
from app.core.config import Settings
from tests.helpers import add_samples, make_server, put_samples

RULES = load_rules(Path(__file__).resolve().parents[2] / "deploy" / "rules" / "static.yml")
T0 = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        telegram_bot_token=None, telegram_chat_id="123", incident_resolve_after_seconds=300
    )


async def alerts(engine: AsyncEngine) -> list:
    async with engine.connect() as c:
        return (
            await c.execute(text("SELECT * FROM alerts ORDER BY started_at, rule_key, label"))
        ).all()


async def incidents(engine: AsyncEngine) -> list:
    async with engine.connect() as c:
        return (await c.execute(text("SELECT * FROM incidents ORDER BY detected_at"))).all()


async def notifications(engine: AsyncEngine) -> list:
    async with engine.connect() as c:
        return (await c.execute(text("SELECT * FROM notifications ORDER BY created_at, id"))).all()


async def audit_actions(engine: AsyncEngine) -> list[str]:
    """Analyzer audit rows for THIS test's alerts/incidents (audit_logs is never truncated)."""
    async with engine.connect() as c:
        rows = await c.execute(
            text(
                "SELECT action FROM audit_logs WHERE actor_id = 'analyzer' AND entity_id IN "
                "(SELECT id::text FROM alerts UNION SELECT id::text FROM incidents) ORDER BY id"
            )
        )
        return [r.action for r in rows]


async def cpu(conn: AsyncConnection, sid: UUID, values: list[float], end: datetime) -> None:
    await add_samples(conn, sid, "cpu.percent", values, end=end)


async def test_single_spike_does_not_fire(engine: AsyncEngine, settings: Settings) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [5, 5, 5, 99], T0)
    res = await run_cycle(engine, RULES, settings, T0)
    assert not res
    assert await alerts(engine) == [] and await incidents(engine) == []


async def test_sustained_breach_fires_alert_incident_notification_audit(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [95, 96, 97, 98, 99], T0)  # 60 s span
    res = await run_cycle(engine, RULES, settings, T0)
    assert (res.fired, res.incidents_opened) == (1, 1)

    (a,) = await alerts(engine)
    assert (a.rule_key, a.severity, a.state, a.detector) == (
        "cpu_high",
        "warning",
        "firing",
        "static",
    )
    assert a.first_breach_at == T0 - timedelta(seconds=60)
    assert a.started_at == T0 and a.resolved_at is None
    assert a.observed_value == 99 and a.threshold_value == 90
    assert a.fingerprint == fingerprint(sid, "cpu_high", "")
    assert "CPU" in a.message

    (i,) = await incidents(engine)
    assert (i.status, i.severity, i.detected_at, i.server_id) == ("open", "warning", T0, sid)
    assert a.incident_id == i.id

    (n,) = await notifications(engine)
    assert (n.kind, n.status, n.channel, n.recipient) == (
        "incident_opened",
        "pending",
        "telegram",
        "123",
    )
    assert n.payload["text"].startswith("🟡 OGOHLANTIRISH | web-1 | CPU")
    assert n.payload["text"].endswith(f"#{n.payload['short_id']}")
    assert await audit_actions(engine) == ["alert.firing", "incident.opened"]


async def test_gap_in_samples_does_not_fire(engine: AsyncEngine, settings: Settings) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        # breaching 60+ s overall but with a 75 s hole: no continuous evidence
        await cpu(c, sid, [99, 99, 99], T0 - timedelta(seconds=105))
        await cpu(c, sid, [99, 99], T0)
    await run_cycle(engine, RULES, settings, T0)
    assert await alerts(engine) == []


async def test_stale_data_does_not_fire(engine: AsyncEngine, settings: Settings) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 6, T0 - timedelta(seconds=120))
    await run_cycle(engine, RULES, settings, T0)
    assert await alerts(engine) == []


async def test_dedup_second_cycle_changes_nothing(engine: AsyncEngine, settings: Settings) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)
    res = await run_cycle(engine, RULES, settings, T0 + timedelta(seconds=1))
    assert not res
    assert len(await alerts(engine)) == 1 and len(await incidents(engine)) == 1
    assert len(await notifications(engine)) == 1


async def test_db_rejects_second_firing_alert_with_same_fingerprint(
    engine: AsyncEngine, settings: Settings
) -> None:
    """Dedup is enforced by the database, not only by the evaluator."""
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)
    with pytest.raises(IntegrityError):
        async with engine.begin() as c:
            await c.execute(
                text(
                    "INSERT INTO alerts (server_id, rule_key, metric, severity, detector, "
                    "message, observed_value, fingerprint) VALUES (:s, 'cpu_high', 'cpu.percent', "
                    "'warning', 'static', 'x', 1, :fp)"
                ),
                {"s": sid, "fp": fingerprint(sid, "cpu_high", "")},
            )


def at(offset: float) -> datetime:
    return T0 + timedelta(seconds=offset)


async def test_hysteresis_resolves_only_after_clear_for_seconds(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)

    # cpu_high clear_for_seconds = 60. Clear samples at 15/30/45 s: run spans 30 s -> firing.
    async with engine.begin() as c:
        await put_samples(c, sid, "cpu.percent", [(15, 5), (30, 5), (45, 5)], T0)
    assert not (await run_cycle(engine, RULES, settings, at(45))).resolved

    # A relapse at 60 s resets the clear window; 75..120 s is only a 45 s clear run.
    async with engine.begin() as c:
        await put_samples(
            c, sid, "cpu.percent", [(60, 99), (75, 5), (90, 5), (105, 5), (120, 5)], T0
        )
    assert not (await run_cycle(engine, RULES, settings, at(120))).resolved
    assert (await alerts(engine))[0].state == "firing"

    # 135 s: clear run 75..135 spans 60 s -> resolved.
    async with engine.begin() as c:
        await put_samples(c, sid, "cpu.percent", [(135, 5)], T0)
    res = await run_cycle(engine, RULES, settings, at(135))
    assert res.resolved == 1
    (a,) = await alerts(engine)
    assert a.state == "resolved" and a.resolved_at == at(135)
    assert await audit_actions(engine) == ["alert.firing", "incident.opened", "alert.resolved"]


async def test_missing_data_never_resolves_an_alert(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)
    # agent went silent: nothing newer than T0, a long time passes
    res = await run_cycle(engine, RULES, settings, at(600))
    assert not res.resolved
    assert (await alerts(engine))[0].state == "firing"


async def test_same_server_alerts_share_one_incident_and_severity_escalates(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)  # warning
    await run_cycle(engine, RULES, settings, T0)

    # 30 s later nginx goes down (critical) and keeps failing for 30 s
    async with engine.begin() as c:
        await put_samples(c, sid, "service.up", [(0, 0), (15, 0), (30, 0)], T0, label="nginx")
        await put_samples(c, sid, "cpu.percent", [(15, 99), (30, 99)], T0)
    res = await run_cycle(engine, RULES, settings, at(30))
    assert (res.fired, res.incidents_opened, res.incidents_escalated) == (1, 0, 1)

    (i,) = await incidents(engine)
    assert i.severity == "critical" and i.status == "open"
    assert i.detected_at == T0  # the first alert's start
    a = await alerts(engine)
    assert {x.incident_id for x in a} == {i.id} and len(a) == 2

    # one message per incident transition, NOT per alert
    n = await notifications(engine)
    assert [x.kind for x in n] == ["incident_opened", "incident_escalated"]
    assert n[1].payload["text"].startswith("⬆️ 🔴 KRITIK (kuchaydi) | web-1 | nginx xizmati")
    assert "incident.escalated" in await audit_actions(engine)

    # a further warning alert on the same incident changes nothing (no extra message)
    async with engine.begin() as c:
        await put_samples(
            c, sid, "mem.percent", [(o, 95) for o in (-30, -15, 0, 15, 30, 45, 60)], T0
        )
    res = await run_cycle(engine, RULES, settings, at(60))
    assert res.fired == 1 and res.incidents_escalated == 0
    assert len(await incidents(engine)) == 1 and len(await notifications(engine)) == 2


async def test_alerts_fired_in_one_cycle_open_one_incident_at_top_severity(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)
        await put_samples(c, sid, "service.up", [(-30, 0), (-15, 0), (0, 0)], T0, label="nginx")
    res = await run_cycle(engine, RULES, settings, T0)
    assert (res.fired, res.incidents_opened, res.incidents_escalated) == (2, 1, 0)
    (i,) = await incidents(engine)
    assert i.severity == "critical" and "nginx" in i.title
    (n,) = await notifications(engine)
    assert n.kind == "incident_opened" and n.payload["text"].startswith("🔴 KRITIK | web-1 | nginx")


async def test_different_servers_get_separate_incidents(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        a = await make_server(c, "web-1")
        b = await make_server(c, "db-1")
        await cpu(c, a, [99] * 5, T0)
        await cpu(c, b, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)
    inc = await incidents(engine)
    assert len(inc) == 2 and {i.server_id for i in inc} == {a, b}
    assert len(await notifications(engine)) == 2


async def _fire_then_clear_cpu(engine: AsyncEngine, settings: Settings) -> UUID:
    """cpu_high fires at T0 and resolves at T0+135 (see the hysteresis test). Returns server id."""
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)
    async with engine.begin() as c:
        await put_samples(c, sid, "cpu.percent", [(o, 5) for o in range(15, 136, 15)], T0)
    res = await run_cycle(engine, RULES, settings, at(135))
    assert res.resolved == 1
    return sid


async def test_incident_auto_resolves_5_min_after_last_alert_cleared(
    engine: AsyncEngine, settings: Settings
) -> None:
    await _fire_then_clear_cpu(engine, settings)
    cleared = at(135)

    # 4 min 59 s after the alert cleared: still open
    assert not (
        await run_cycle(engine, RULES, settings, cleared + timedelta(seconds=299))
    ).incidents_resolved
    assert (await incidents(engine))[0].status == "open"

    res = await run_cycle(engine, RULES, settings, cleared + timedelta(seconds=300))
    assert res.incidents_resolved == 1
    (i,) = await incidents(engine)
    assert i.status == "resolved"
    assert i.resolved_at == cleared  # the real end of the problem
    n = await notifications(engine)
    assert [x.kind for x in n] == ["incident_opened", "incident_resolved"]
    assert n[1].payload["text"].startswith("✅ Hal bo'ldi | web-1 | davomiyligi 2 daq 15 s | #")
    assert (await audit_actions(engine))[-1] == "incident.resolved"
    # idempotent
    assert not await run_cycle(engine, RULES, settings, cleared + timedelta(seconds=400))
    assert len(await notifications(engine)) == 2


async def test_refire_inside_quiet_period_rejoins_the_open_incident(
    engine: AsyncEngine, settings: Settings
) -> None:
    sid = await _fire_then_clear_cpu(engine, settings)
    async with engine.begin() as c:
        await put_samples(c, sid, "cpu.percent", [(o, 99) for o in range(150, 211, 15)], T0)
    res = await run_cycle(engine, RULES, settings, at(210))
    assert res.fired == 1 and res.incidents_opened == 0
    assert len(await incidents(engine)) == 1
    a = await alerts(engine)
    assert [x.state for x in a] == ["resolved", "firing"]  # new alert row, same incident
    assert a[0].incident_id == a[1].incident_id
    # the quiet-period clock restarts: an incident with a firing alert is never auto-resolved
    assert not (await run_cycle(engine, RULES, settings, at(900))).incidents_resolved


async def test_new_incident_after_previous_one_resolved(
    engine: AsyncEngine, settings: Settings
) -> None:
    sid = await _fire_then_clear_cpu(engine, settings)
    await run_cycle(engine, RULES, settings, at(135 + 300))
    async with engine.begin() as c:
        await put_samples(c, sid, "cpu.percent", [(o, 99) for o in range(480, 541, 15)], T0)
    res = await run_cycle(engine, RULES, settings, at(540))
    assert res.incidents_opened == 1
    assert [i.status for i in await incidents(engine)] == ["resolved", "open"]


async def test_maintenance_server_opens_no_new_alerts(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await c.execute(text("UPDATE servers SET status = 'maintenance' WHERE id = :i"), {"i": sid})
        await cpu(c, sid, [99] * 5, T0)
    await run_cycle(engine, RULES, settings, T0)
    assert await alerts(engine) == []


async def test_label_glob_filters_series(engine: AsyncEngine, settings: Settings) -> None:
    rules = [r.model_copy(update={"label_glob": "/data*"}) for r in RULES if r.key == "disk_crit"]
    async with engine.begin() as c:
        sid = await make_server(c)
        for label in ("/", "/data", "/data2"):
            await put_samples(
                c, sid, "disk.used_percent", [(-30, 99), (-15, 99), (0, 99)], T0, label=label
            )
    await run_cycle(engine, rules, settings, T0)
    assert sorted(a.label for a in await alerts(engine)) == ["/data", "/data2"]


# ------------------------------------------------------------------------ heartbeat


async def test_heartbeat_rule_offline_server_fires_and_resolves_when_online(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await c.execute(
            text("UPDATE servers SET status = 'offline', last_seen_at = :ls WHERE id = :i"),
            {"ls": T0 - timedelta(seconds=75), "i": sid},
        )
    res = await run_cycle(engine, RULES, settings, T0)
    assert (res.fired, res.incidents_opened) == (1, 1)
    (a,) = await alerts(engine)
    assert (a.rule_key, a.severity, a.metric) == ("server_offline", "critical", "heartbeat")
    assert a.first_breach_at == T0 - timedelta(seconds=75)
    (n,) = await notifications(engine)
    assert n.payload["text"].startswith("🔴 KRITIK | web-1 | Server aloqada emas")

    assert not await run_cycle(engine, RULES, settings, at(15))  # dedup

    async with engine.begin() as c:
        await c.execute(text("UPDATE servers SET status = 'online' WHERE id = :i"), {"i": sid})
    res = await run_cycle(engine, RULES, settings, at(30))
    assert res.resolved == 1
    assert (await alerts(engine))[0].state == "resolved"


async def test_inactive_or_online_servers_do_not_trigger_heartbeat(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        await make_server(c, "a")  # status unknown
        d = await make_server(c, "b")
        await c.execute(
            text("UPDATE servers SET status = 'offline', is_active = false WHERE id = :i"),
            {"i": d},
        )
    await run_cycle(engine, RULES, settings, T0)
    assert await alerts(engine) == []


async def _set_status(engine: AsyncEngine, sid: UUID, status: str) -> None:
    async with engine.begin() as c:
        await c.execute(
            text("UPDATE servers SET status = :s WHERE id = :id"), {"s": status, "id": sid}
        )


async def test_stale_firing_alert_resolved_as_no_data(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [95, 96, 97, 98, 99], T0)
    await run_cycle(engine, RULES, settings, T0)
    (a,) = await alerts(engine)
    assert a.state == "firing"
    await _set_status(engine, sid, "online")

    # 599 s without samples: not yet stale. 601 s: resolved with reason no_data.
    await run_cycle(engine, RULES, settings, T0 + timedelta(seconds=599))
    assert (await alerts(engine))[0].state == "firing"
    res = await run_cycle(engine, RULES, settings, T0 + timedelta(seconds=601))
    assert res.resolved == 1
    (a,) = await alerts(engine)
    assert a.state == "resolved" and a.resolved_at == T0 + timedelta(seconds=601)
    async with engine.connect() as c:
        reason = await c.scalar(
            text(
                "SELECT details->>'reason' FROM audit_logs "
                "WHERE action = 'alert.resolved' AND entity_id = :id"
            ),
            {"id": str(a.id)},
        )
    assert reason == "no_data"


async def test_incident_resolved_text_mentions_no_data_reason(
    engine: AsyncEngine, settings: Settings
) -> None:
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [95, 96, 97, 98, 99], T0)
    await run_cycle(engine, RULES, settings, T0)
    await _set_status(engine, sid, "online")
    await run_cycle(engine, RULES, settings, T0 + timedelta(seconds=601))  # alert -> no_data
    res = await run_cycle(engine, RULES, settings, T0 + timedelta(seconds=601 + 300))
    assert res.incidents_resolved == 1
    text_ = (await notifications(engine))[-1].payload["text"]
    assert text_.startswith("✅ Hal bo'ldi | web-1")
    assert "no_data" in text_ and "tasdiqlanmadi" in text_


async def test_incident_resolved_text_has_no_reason_on_real_recovery(
    engine: AsyncEngine, settings: Settings
) -> None:
    await _fire_then_clear_cpu(engine, settings)
    await run_cycle(engine, RULES, settings, at(135) + timedelta(seconds=300))
    assert "no_data" not in (await notifications(engine))[-1].payload["text"]


async def test_stale_alert_kept_while_server_not_online(
    engine: AsyncEngine, settings: Settings
) -> None:
    """Offline servers are handled by the heartbeat rule; no_data resolve only applies online."""
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [95, 96, 97, 98, 99], T0)
    await run_cycle(engine, RULES, settings, T0)
    await _set_status(engine, sid, "offline")
    await run_cycle(engine, RULES, settings, T0 + timedelta(seconds=900))
    assert [x.state for x in await alerts(engine) if x.rule_key == "cpu_high"] == ["firing"]


async def test_alert_with_recent_samples_is_not_resolved_as_no_data(
    engine: AsyncEngine, settings: Settings
) -> None:
    """Old alert, server online, but its series still reports (still breaching): must stay
    firing. Also isolates the NOT EXISTS condition from the started_at condition."""
    async with engine.begin() as c:
        sid = await make_server(c)
        await cpu(c, sid, [95, 96, 97, 98, 99], T0)
    await run_cycle(engine, RULES, settings, T0)
    await _set_status(engine, sid, "online")
    later = T0 + timedelta(seconds=1200)
    async with engine.begin() as c:
        await cpu(c, sid, [95, 96, 97, 98, 99], later)
    res = await run_cycle(engine, RULES, settings, later)
    assert res.resolved == 0
    assert [x.state for x in await alerts(engine)] == ["firing"]


async def test_no_data_resolve_is_per_label(engine: AsyncEngine, settings: Settings) -> None:
    """disk_warn firing for /data; '/' keeps reporting but /data vanished => only /data resolves,
    while a still-reporting breaching label stays firing."""
    async with engine.begin() as c:
        sid = await make_server(c)
        await add_samples(c, sid, "disk.used_percent", [90, 90, 90], end=T0, label="/data")
        await add_samples(c, sid, "disk.used_percent", [90, 90, 90], end=T0, label="/logs")
    await run_cycle(engine, RULES, settings, T0)
    assert {a.label for a in await alerts(engine) if a.rule_key == "disk_warn"} == {
        "/data",
        "/logs",
    }
    await _set_status(engine, sid, "online")
    later = T0 + timedelta(seconds=1200)
    async with engine.begin() as c:
        await add_samples(c, sid, "disk.used_percent", [90, 90, 90], end=later, label="/logs")
    await run_cycle(engine, RULES, settings, later)
    states = {a.label: a.state for a in await alerts(engine) if a.rule_key == "disk_warn"}
    assert states == {"/data": "resolved", "/logs": "firing"}


async def test_test_database_has_yesterdays_partition(engine: AsyncEngine) -> None:
    """Regression: the migration only creates partitions from today on, so the tests above (they
    write samples up to ~2.5 min before T0) failed in the first minutes after 00:00 UTC with
    'no partition of relation metric_samples found for row'."""
    async with engine.connect() as conn:
        name = f"metric_samples_p{(datetime.now(UTC) - timedelta(days=1)):%Y%m%d}"
        assert await conn.scalar(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": name})
