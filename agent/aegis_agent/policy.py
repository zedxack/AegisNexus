"""Local action policy from agent.yml (`actions:`) - the agent's own allowlist (ADR 0005).

Default-deny: an action type is allowed only if it has an entry under `actions:`. The backend
can ask for anything in its registry; the agent still refuses whatever this policy omits.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

ACTION_TYPES = ("diagnostics.collect", "service.restart", "disk.cleanup", "process.kill_top")
STOP_SIGNALS = ("TERM", "INT", "QUIT", "HUP")


class PolicyError(Exception):
    """Invalid `actions:` section (reported by the config loader as a ConfigError)."""


@dataclass(frozen=True)
class ServiceRestartSpec:
    name: str
    method: str  # "exec" | "systemd"
    process: str | None = None  # exec: process name whose PIDs are stopped
    start: tuple[str, ...] = ()  # exec: argv that starts the service (no shell)
    stop_signal: str = "TERM"
    stop_grace_seconds: float = 10.0
    unit: str | None = None  # systemd: unit name for `systemctl restart`
    verify: tuple[str, ...] = ()  # names of `services:` checks that must pass afterwards
    verify_timeout_seconds: float = 15.0


@dataclass(frozen=True)
class ActionsPolicy:
    allowed: frozenset[str] = frozenset()
    # Upper bound per type; the effective timeout is min(backend's, this).
    timeout_seconds: Mapping[str, float] = field(default_factory=dict)
    restart_services: Mapping[str, ServiceRestartSpec] = field(default_factory=dict)
    systemctl_path: str = "systemctl"
    cleanup_paths: tuple[str, ...] = ()
    cleanup_max_files: int = 1000
    protected_names: frozenset[str] = frozenset()
    kill_grace_seconds: float = 5.0
    kill_min_cpu_percent: float = 5.0


def _num(value: Any, what: str, minimum: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError) as e:
        raise PolicyError(f"{what} must be a number") from e
    if v < minimum:
        raise PolicyError(f"{what} must be >= {minimum:g}")
    return v


def _str_list(value: Any, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
        raise PolicyError(f"{what} must be a list of non-empty strings")
    return tuple(value)


def _parse_service(name: str, raw: Any, check_names: set[str]) -> ServiceRestartSpec:
    if not isinstance(raw, dict):
        raise PolicyError(f"service.restart.services.{name} must be a mapping")
    method = raw.get("method", "exec")
    verify = _str_list(raw.get("verify", []), f"services.{name}.verify")
    unknown = [v for v in verify if v not in check_names]
    if unknown:
        raise PolicyError(f"services.{name}.verify refers to undeclared checks {unknown}")
    common: dict[str, Any] = {
        "name": name,
        "method": method,
        "verify": verify,
        "verify_timeout_seconds": _num(raw.get("verify_timeout_seconds", 15), "verify_timeout", 1),
    }
    if method == "exec":
        signal_name = str(raw.get("stop_signal", "TERM")).upper()
        if signal_name not in STOP_SIGNALS:
            raise PolicyError(f"services.{name}.stop_signal must be one of {STOP_SIGNALS}")
        if not isinstance(raw.get("process"), str) or not raw["process"]:
            raise PolicyError(f"services.{name}: method exec needs `process` (name to stop)")
        return ServiceRestartSpec(
            process=raw["process"],
            start=_str_list(raw.get("start"), f"services.{name}.start (argv list)"),
            stop_signal=signal_name,
            stop_grace_seconds=_num(raw.get("stop_grace_seconds", 10), "stop_grace_seconds", 0),
            **common,
        )
    if method == "systemd":
        unit = raw.get("unit")
        if not isinstance(unit, str) or not unit or unit.startswith("-"):
            raise PolicyError(f"services.{name}: method systemd needs a `unit`")
        return ServiceRestartSpec(unit=unit, **common)
    raise PolicyError(f"services.{name}: method must be exec or systemd, got {method!r}")


def parse_actions(raw: Any, check_names: set[str]) -> ActionsPolicy:
    if raw is None:
        return ActionsPolicy()
    if not isinstance(raw, dict):
        raise PolicyError("`actions` must be a mapping")
    unknown = sorted(set(raw) - set(ACTION_TYPES) - {"systemctl_path"})
    if unknown:
        raise PolicyError(f"unknown action type(s) in actions: {unknown} (known: {ACTION_TYPES})")

    timeouts: dict[str, float] = {}
    values: dict[str, Any] = {}
    for atype in ACTION_TYPES:
        if atype not in raw:
            continue
        section = raw[atype] if raw[atype] is not None else {}
        if not isinstance(section, dict):
            raise PolicyError(f"actions.{atype} must be a mapping")
        if "timeout_seconds" in section:
            timeouts[atype] = _num(section["timeout_seconds"], f"{atype}.timeout_seconds", 1)

    services: dict[str, ServiceRestartSpec] = {}
    if "service.restart" in raw:
        decl = (raw["service.restart"] or {}).get("services") or {}
        if not isinstance(decl, dict):
            raise PolicyError("service.restart.services must be a mapping")
        for name, spec in decl.items():
            services[str(name)] = _parse_service(str(name), spec, check_names)
    if "disk.cleanup" in raw:
        sec = raw["disk.cleanup"] or {}
        paths = _str_list(sec.get("allowed_cleanup_paths", []), "allowed_cleanup_paths")
        for p in paths:
            if not p.startswith("/") or os.path.realpath(p) == "/":
                raise PolicyError(
                    f"allowed_cleanup_paths: {p!r} must be an absolute, non-root path"
                )
        values["cleanup_paths"] = paths
        values["cleanup_max_files"] = int(_num(sec.get("max_files", 1000), "max_files", 1))
    if "process.kill_top" in raw:
        sec = raw["process.kill_top"] or {}
        values["protected_names"] = frozenset(
            _str_list(sec.get("protected_names", []), "protected_names")
        )
        values["kill_grace_seconds"] = _num(sec.get("grace_seconds", 5), "grace_seconds", 0)
        values["kill_min_cpu_percent"] = _num(sec.get("min_cpu_percent", 5), "min_cpu_percent", 0)

    return ActionsPolicy(
        allowed=frozenset(a for a in ACTION_TYPES if a in raw),
        timeout_seconds=timeouts,
        restart_services=services,
        systemctl_path=str(raw.get("systemctl_path", "systemctl")),
        **values,
    )
