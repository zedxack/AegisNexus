from pathlib import Path

import pytest

from aegis_agent.config import ConfigError, load_config

YAML = """
backend_url: http://backend:8000/
interval_seconds: 15
tls_ca_path: /etc/ca.pem
services:
  - {name: nginx, type: process, process: nginx}
  - {name: http, type: tcp, host: 127.0.0.1, port: 80}
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "agent.yml"
    p.write_text(text)
    return p


def test_load_config_ok(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, YAML), {"AGENT_TOKEN": "tok", "AGENT_HOSTNAME": "web-01"})
    assert cfg.backend_url == "http://backend:8000"
    assert cfg.hostname == "web-01"
    assert cfg.tls_ca_path == "/etc/ca.pem"
    assert [(s.name, s.type, s.port) for s in cfg.services] == [
        ("nginx", "process", None),
        ("http", "tcp", 80),
    ]
    assert "tok" not in repr(cfg)  # the token must never leak into logs


def test_token_required(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="AGENT_TOKEN"):
        load_config(write(tmp_path, YAML), {})


def test_bad_service_type(tmp_path: Path) -> None:
    bad = "backend_url: http://x\nservices:\n  - {name: a, type: systemd}\n"
    with pytest.raises(ConfigError, match="unknown type"):
        load_config(write(tmp_path, bad), {"AGENT_TOKEN": "t"})


def test_extra_disk_mounts_are_reported_even_on_tmpfs(tmp_path: Path) -> None:
    from dataclasses import replace

    from aegis_agent.collector import Collector

    cfg = load_config(
        write(tmp_path, YAML + f"extra_disk_mounts: [{tmp_path}]\n"), {"AGENT_TOKEN": "t"}
    )
    assert cfg.extra_disk_mounts == (str(tmp_path),)
    samples = Collector(replace(cfg, metric_source="psutil")).collect()
    labels = [s.label for s in samples if s.metric == "disk.used_percent"]
    assert str(tmp_path) in labels
    assert load_config(write(tmp_path, YAML), {"AGENT_TOKEN": "t"}).extra_disk_mounts == ()


# ----------------------------------------------------------------- actions policy

ROOT = Path(__file__).resolve().parents[2]


def test_default_policy_allows_nothing(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, YAML), {"AGENT_TOKEN": "t"})
    assert cfg.actions.allowed == frozenset() and cfg.command_poll_seconds == 5


@pytest.mark.parametrize(
    ("node", "allowed"),
    [
        ("web", {"diagnostics.collect", "service.restart", "disk.cleanup", "process.kill_top"}),
        ("db", {"diagnostics.collect", "service.restart"}),
        ("file", {"diagnostics.collect", "service.restart"}),
    ],
)
def test_committed_testbed_policies_load(node: str, allowed: set[str]) -> None:
    cfg = load_config(ROOT / "testbed" / "nodes" / node / "agent.yml", {"AGENT_TOKEN": "t"})
    assert cfg.actions.allowed == allowed
    for spec in cfg.actions.restart_services.values():
        assert spec.method == "exec" and spec.start and spec.verify


def test_web_policy_details() -> None:
    p = load_config(ROOT / "testbed/nodes/web/agent.yml", {"AGENT_TOKEN": "t"}).actions
    assert p.cleanup_paths == ("/data",) and p.protected_names == {"nginx", "tini"}
    assert p.restart_services["nginx"].start == ("nginx", "-g", "daemon off;")


@pytest.mark.parametrize(
    ("actions", "message"),
    [
        ("{rm.rf: {}}", "unknown action type"),
        ("{service.restart: {services: {x: {method: exec, process: x, start: 'x -y'}}}}", "list"),
        ("{service.restart: {services: {x: {method: exec, start: [x]}}}}", "process"),
        ("{service.restart: {services: {x: {method: systemd}}}}", "unit"),
        ("{service.restart: {services: {x: {method: systemd, unit: --now}}}}", "unit"),
        ("{service.restart: {services: {x: {method: cron}}}}", "exec or systemd"),
        (
            "{service.restart: {services: {x: {method: systemd, unit: u, verify: [ghost]}}}}",
            "undeclared",
        ),
        ("{disk.cleanup: {allowed_cleanup_paths: [/]}}", "non-root"),
        ("{disk.cleanup: {allowed_cleanup_paths: [/data/../..]}}", "non-root"),
        ("{disk.cleanup: {allowed_cleanup_paths: [relative]}}", "absolute"),
        ("{process.kill_top: {grace_seconds: -1}}", ">= 0"),
        ("{diagnostics.collect: 5}", "mapping"),
    ],
)
def test_invalid_policies_fail_at_load(tmp_path: Path, actions: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, YAML + f"actions: {actions}\n"), {"AGENT_TOKEN": "t"})


@pytest.mark.parametrize(
    "setting",
    [
        "buffer_path: relative.db",
        "buffer_max_mb: 0",
        "buffer_max_rows: true",
        "buffer_max_age_seconds: .nan",
        "buffer_max_age_seconds: 86401",
    ],
)
def test_invalid_buffer_settings(tmp_path: Path, setting: str) -> None:
    with pytest.raises(ConfigError, match=setting.split(":")[0]):
        load_config(write(tmp_path, YAML + setting), {"AGENT_TOKEN": "t"})


def test_buffer_settings(tmp_path: Path) -> None:
    cfg = load_config(
        write(
            tmp_path,
            YAML + f"buffer_path: {tmp_path}/queue.db\nbuffer_max_mb: 2\nbuffer_max_rows: 40\n",
        ),
        {"AGENT_TOKEN": "t"},
    )
    assert cfg.buffer_path == tmp_path / "queue.db"
    assert (cfg.buffer_max_mb, cfg.buffer_max_rows) == (2, 40)
