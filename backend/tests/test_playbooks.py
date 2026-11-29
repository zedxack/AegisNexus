"""Playbook loading, validation, templating safety and DB sync (real DB)."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.responder.playbooks import (
    LoadedPlaybook,
    Playbook,
    PlaybookError,
    load_playbooks,
    render_template,
    sync_playbooks,
)
from app.services.command_types import CommandValidationError, validate_command
from tests.responder_helpers import playbook_dict

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "deploy" / "playbooks"


def write(tmp_path: Path, name: str, data: dict[str, Any]) -> None:
    (tmp_path / name).write_text(yaml.safe_dump(data, allow_unicode=True))


def test_the_five_default_playbooks_load() -> None:
    loaded = {lp.playbook.key: lp.playbook for lp in load_playbooks(DEFAULT_DIR)}
    assert {k: v.risk_level for k, v in loaded.items()} == {
        "restart_failed_service": "L1",
        "cleanup_old_logs": "L2",
        "collect_diagnostics": "L1",
        "kill_cpu_hog": "L3",
        "kill_mem_hog": "L3",
    }
    assert all(lp.sha256 for lp in load_playbooks(DEFAULT_DIR))


def restart(params: dict[str, Any]) -> dict[str, Any]:
    return {"steps": [{"type": "service.restart", "params": params}]}


@pytest.mark.parametrize(
    ("patch", "needle"),
    [
        ({"steps": [{"type": "shell.exec", "params": {"cmd": "id"}}]}, "unknown command type"),
        (restart({"service": "{secret}"}), "unknown placeholder"),
        (restart({"service": "{label"}), "unbalanced"),
        (restart({"service": "{label.__class__}"}), "unknown placeholder"),
        (restart({"service": "a b"}), "invalid params"),
        (restart({"service": "x", "evil": 1}), "invalid params"),
        ({"steps": []}, "at least 1"),
        ({"risk_level": "L4"}, "risk_level"),
        ({"surprise": 1}, "surprise"),
        ({"trigger": {"rule_keys": [], "min_severity": "fatal"}}, "min_severity"),
        ({"post_check": {"within_seconds": 0, "expect": "alert_resolved"}}, "within_seconds"),
        ({"post_check": {"within_seconds": 5, "expect": "nonsense"}}, "expect"),
        ({"cooldown_seconds": -1}, "cooldown_seconds"),
        ({"risk_level": "L3"}, "approval_timeout_seconds"),  # L3 needs it
        ({"approval_timeout_seconds": 60}, "only meaningful for L3"),
        (
            {"steps": [{"type": "process.kill_top", "params": {"by": "cpu"}}]},
            "needs risk level >= L3",
        ),
        (
            {"steps": [{"type": "disk.cleanup",
                        "params": {"path": "/data", "older_than_minutes": 1}}]},
            "needs risk level >= L2",
        ),
        (
            {"post_check": {"within_seconds": 5, "expect": {
                "metric": "nope.metric", "op": "<", "value": 1, "for_seconds": 1}}},
            "unknown metric",
        ),
    ],
)  # fmt: skip
def test_invalid_playbooks_are_refused(tmp_path: Path, patch: dict[str, Any], needle: str) -> None:
    write(tmp_path, "bad.yml", playbook_dict() | patch)
    with pytest.raises(PlaybookError, match=needle):
        load_playbooks(tmp_path)


def test_duplicate_keys_empty_dir_and_bad_yaml_are_refused(tmp_path: Path) -> None:
    with pytest.raises(PlaybookError, match="no \\*.yml"):
        load_playbooks(tmp_path)
    write(tmp_path, "a.yml", playbook_dict())
    write(tmp_path, "b.yml", playbook_dict())
    with pytest.raises(PlaybookError, match="duplicate key"):
        load_playbooks(tmp_path)
    (tmp_path / "b.yml").write_text("key: [unclosed")
    with pytest.raises(PlaybookError, match="invalid YAML"):
        load_playbooks(tmp_path)
    with pytest.raises(PlaybookError, match="does not exist"):
        load_playbooks(tmp_path / "missing")


def test_templating_is_plain_substitution_and_never_rescans() -> None:
    assert render_template("{label}@{hostname}", label="nginx", hostname="web-01") == "nginx@web-01"
    # A value that itself looks like a placeholder or format spec stays literal data.
    assert render_template("{label}", label="{hostname}", hostname="h") == "{hostname}"
    assert render_template("{label}", label="{0.__class__}", hostname="h") == "{0.__class__}"


def test_injected_label_is_data_and_fails_command_validation() -> None:
    pb = Playbook.model_validate(playbook_dict())
    for evil in ("nginx; reboot", "$(id)", "a b", "x\nrm", "../../etc", ""):
        step = pb.render_steps(label=evil, hostname="h")[0]
        assert step["params"] == {"service": evil}  # carried verbatim, as data
        with pytest.raises(CommandValidationError):
            validate_command(step["type"], step["params"])


def test_trigger_and_role_matching() -> None:
    pb = Playbook.model_validate(
        playbook_dict(
            trigger={"rule_keys": ["disk_warn", "disk_crit"], "label_glob": "/data*",
                     "min_severity": "warning"},
            applies_to_roles=["web"],
            steps=[{"type": "diagnostics.collect"}],
        )
    )  # fmt: skip
    t = pb.trigger
    assert t.matches("disk_warn", "/data", "warning")
    assert t.matches("disk_crit", "/data/x", "critical")
    assert not t.matches("cpu_high", "/data", "critical")  # rule
    assert not t.matches("disk_warn", "/var", "critical")  # label glob
    assert not t.matches("disk_warn", "/data", "info")  # severity
    multi = Playbook.model_validate(
        playbook_dict(trigger={"label_glob": ["nginx", "post*"]}, applies_to_roles=[])
    ).trigger
    assert multi.matches("x", "nginx", "info") and multi.matches("x", "postgres", "info")
    assert not multi.matches("x", "http", "info")
    assert pb.applies_to("web") and not pb.applies_to("db") and not pb.applies_to(None)
    assert Playbook.model_validate(
        playbook_dict(steps=[{"type": "diagnostics.collect"}], trigger={})
    ).trigger.matches("anything", "", "warning")  # empty rule_keys = any rule


def lp(sha: str, **over: Any) -> LoadedPlaybook:
    return LoadedPlaybook(Playbook.model_validate(playbook_dict(**over)), sha, Path("x.yml"))


async def test_sync_versions_updates_and_removals(engine: AsyncEngine) -> None:
    async with engine.connect() as c:
        mark = int(await c.scalar(text("SELECT coalesce(max(id), 0) FROM audit_logs")) or 0)

    async def row() -> Any:
        async with engine.connect() as c:
            return (await c.execute(text("SELECT * FROM playbooks"))).one()

    async with engine.begin() as c:
        assert await sync_playbooks(c, [lp("sha1")]) == {"restart_failed_service": "created"}
    r = await row()
    assert (r.version, r.source_sha256, r.enabled, r.risk_level) == (1, "sha1", True, "L1")

    async with engine.begin() as c:
        assert (await sync_playbooks(c, [lp("sha1")]))["restart_failed_service"] == "unchanged"
    assert (await row()).version == 1

    # an operator disables it with the CLI; a restart with the SAME file keeps that decision
    async with engine.begin() as c:
        await c.execute(text("UPDATE playbooks SET enabled = false"))
        await sync_playbooks(c, [lp("sha1")])
    assert (await row()).enabled is False

    # the file changes: version + 1, definition replaced, enabled follows the file again
    async with engine.begin() as c:
        out = await sync_playbooks(c, [lp("sha2", cooldown_seconds=999, name="New name")])
    r = await row()
    assert out["restart_failed_service"] == "updated"
    assert (r.version, r.source_sha256, r.enabled, r.name) == (2, "sha2", True, "New name")
    assert r.definition["cooldown_seconds"] == 999

    # the file disappears: the playbook is disabled and can never trigger again
    async with engine.begin() as c:
        other = lp(
            "sha3", key="other_one", steps=[{"type": "diagnostics.collect"}], post_check=None
        )
        out = await sync_playbooks(c, [other])
    assert out == {"other_one": "created", "restart_failed_service": "removed"}
    async with engine.connect() as c:
        enabled = {
            r.key: r.enabled for r in await c.execute(text("SELECT key, enabled FROM playbooks"))
        }
    assert enabled == {"restart_failed_service": False, "other_one": True}
    async with engine.connect() as c:
        acts = [
            r.action
            for r in await c.execute(
                text("SELECT action FROM audit_logs WHERE entity_id = 'restart_failed_service' "
                     "AND id > :m ORDER BY id"),
                {"m": mark},
            )
        ]  # fmt: skip
    assert acts == ["playbook.created", "playbook.updated", "playbook.removed"]


@pytest.mark.parametrize("for_seconds", [105, 120, 500])
def test_unsatisfiable_metric_post_check_is_refused(tmp_path: Path, for_seconds: int) -> None:
    write(
        tmp_path, "p.yml",
        playbook_dict(post_check={"within_seconds": 120, "expect": {
            "metric": "disk.used_percent", "label": "/data", "op": "<", "value": 85,
            "for_seconds": for_seconds}}),
    )  # fmt: skip
    with pytest.raises(PlaybookError, match="can never pass"):
        load_playbooks(tmp_path)
