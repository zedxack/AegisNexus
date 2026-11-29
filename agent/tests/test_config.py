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
