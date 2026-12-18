import math
import os
import socket
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from aegis_agent.policy import ActionsPolicy, PolicyError, parse_actions
from aegis_agent.services import ServiceCheck


class ConfigError(Exception):
    pass


def default_buffer_path() -> Path:
    state = os.environ.get("XDG_STATE_HOME")
    root = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local/state"
    return root / "aegis-agent" / "metrics.sqlite3"


@dataclass(frozen=True)
class Config:
    backend_url: str
    hostname: str
    token: str = field(repr=False)
    interval_seconds: float = 15.0
    services: tuple[ServiceCheck, ...] = ()
    tls_ca_path: str | None = None
    metric_source: str = "auto"  # auto | psutil | cgroup
    buffer_max_age_seconds: float = 3600.0
    buffer_path: Path = field(default_factory=default_buffer_path)
    buffer_max_mb: int = 32
    buffer_max_rows: int = 100_000
    # Mount points always reported as disk.used_percent, whatever their filesystem type
    # (the default scan only knows disk-backed filesystems, not e.g. a small tmpfs).
    extra_disk_mounts: tuple[str, ...] = ()
    # Command channel (ADR 0005): poll interval and the agent's own action allowlist.
    command_poll_seconds: float = 5.0
    actions: ActionsPolicy = field(default_factory=ActionsPolicy)


def load_config(path: Path, env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot read config {path}: {e}") from e

    token = env.get("AGENT_TOKEN", "").strip()
    if not token:
        raise ConfigError("AGENT_TOKEN environment variable is required")
    if "backend_url" not in raw:
        raise ConfigError("backend_url is required")

    interval = float(raw.get("interval_seconds", 15))
    if interval < 1:
        raise ConfigError("interval_seconds must be >= 1")
    source = raw.get("metric_source", "auto")
    if source not in ("auto", "psutil", "cgroup"):
        raise ConfigError("metric_source must be auto, psutil or cgroup")

    services = []
    for item in raw.get("services") or []:
        try:
            kind = item["type"]
            name = item["name"]
            if kind == "process":
                services.append(
                    ServiceCheck(name=name, type=kind, process=item.get("process", name))
                )
            elif kind == "tcp":
                services.append(
                    ServiceCheck(
                        name=name,
                        type=kind,
                        host=item.get("host", "127.0.0.1"),
                        port=int(item["port"]),
                    )
                )
            else:
                raise ConfigError(f"service {name!r}: unknown type {kind!r} (use process or tcp)")
        except KeyError as e:
            raise ConfigError(f"service entry {item!r} is missing {e}") from e

    poll = float(raw.get("command_poll_seconds", 5))
    if poll < 1:
        raise ConfigError("command_poll_seconds must be >= 1")
    try:
        actions = parse_actions(raw.get("actions"), {s.name for s in services})
    except PolicyError as e:
        raise ConfigError(f"actions: {e}") from e

    path = default_buffer_path()
    if "buffer_path" in raw:
        value = raw["buffer_path"]
        if not isinstance(value, str) or not Path(value).is_absolute() or Path(value) == Path("/"):
            raise ConfigError("buffer_path must be an absolute SQLite file path")
        path = Path(value)
    limits = {}
    for key, default, maximum in (
        ("buffer_max_mb", 32, 1024),
        ("buffer_max_rows", 100_000, 1_000_000),
    ):
        value = raw.get(key, default)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ConfigError(f"{key} must be an integer between 1 and {maximum}")
        limits[key] = value
    try:
        max_age = float(raw.get("buffer_max_age_seconds", 3600))
    except (TypeError, ValueError) as e:
        raise ConfigError("buffer_max_age_seconds must be a positive number up to 86400") from e
    if not math.isfinite(max_age) or not 0 < max_age <= 86400:
        raise ConfigError("buffer_max_age_seconds must be a positive number up to 86400")

    return Config(
        backend_url=str(raw["backend_url"]).rstrip("/"),
        hostname=env.get("AGENT_HOSTNAME") or raw.get("hostname") or socket.gethostname(),
        token=token,
        interval_seconds=interval,
        services=tuple(services),
        tls_ca_path=raw.get("tls_ca_path"),
        metric_source=source,
        buffer_max_age_seconds=max_age,
        buffer_path=path,
        buffer_max_mb=limits["buffer_max_mb"],
        buffer_max_rows=limits["buffer_max_rows"],
        extra_disk_mounts=tuple(str(m) for m in raw.get("extra_disk_mounts") or []),
        command_poll_seconds=poll,
        actions=actions,
    )
