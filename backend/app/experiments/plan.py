"""Experiment plan (YAML) parsing and validation. The plan file is hashed (sha256) and stored with
every run, so a result can always be tied to the exact scenarios that produced it."""

import hashlib
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.experiments import faultcode

NODES = ("web-01", "db-01", "file-01")
KINDS = (
    "stop-service",
    "cpu",
    "mem",
    "disk",
    "cpu-sustained",
    "mem-leak",
    "disk-trend",
    "service-flap",
    "cpu-mem",
    "disk-io",
    "net-burst",
    "mem-sawtooth",
    "none",
)
PROFILES = ("idle", "normal", "busy")

Node = Literal["web-01", "db-01", "file-01"]
Kind = Literal[
    "stop-service",
    "cpu",
    "mem",
    "disk",
    "cpu-sustained",
    "mem-leak",
    "disk-trend",
    "service-flap",
    "cpu-mem",
    "disk-io",
    "net-burst",
    "mem-sawtooth",
    "none",
]
Profile = Literal["idle", "normal", "busy"]

# Parameters each kind understands (anything else in a plan is rejected: typos must not pass).
ALLOWED_PARAMS: dict[str, set[str]] = {
    "stop-service": set(),
    "cpu": set(),
    "mem": set(),
    "disk": set(),
    "cpu-sustained": {"target_percent"},
    "mem-leak": {"target_percent"},
    "disk-trend": {"target_percent"},
    "service-flap": {"down_seconds", "up_seconds"},
    # held-out kinds (Stage 9): the names are defined once, in faultcode.DEFAULTS
    **{k: set(v) for k, v in faultcode.DEFAULTS.items()},
    "none": {"burst_count", "burst_seconds", "burst_gap_seconds"},
}


class PlanError(Exception):
    pass


class Isolation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["node", "all"] = "node"
    timeout_seconds: int = Field(default=1800, ge=30, le=86400)
    wait_incident_closed: bool = True


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    node: Node
    kind: Kind
    duration_seconds: int = Field(ge=1, le=7200)
    subtle: bool = False
    expected_rules: list[str] = Field(default_factory=list)
    params: dict[str, float] = Field(default_factory=dict)
    profile: Profile | None = None  # load profile override for this scenario only

    @model_validator(mode="after")
    def _check(self) -> "Scenario":
        extra = set(self.params) - ALLOWED_PARAMS[self.kind]
        if extra:
            raise ValueError(f"unknown params for kind {self.kind}: {sorted(extra)}")
        if self.kind == "none" and (self.subtle or self.expected_rules):
            raise ValueError("a negative scenario (kind none) cannot be subtle or expect rules")
        for k in ("target_percent", "cpu_percent", "mem_percent", "high_percent"):
            if k in self.params and not 1 <= self.params[k] <= 99:
                raise ValueError(f"{k} must be in 1..99")
        for k in ("target_mbps", "file_mb", "ramp_seconds", "period_seconds"):
            if k in self.params and not 0 < self.params[k] <= 1000:
                raise ValueError(f"{k} must be in (0, 1000]")
        return self


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    description: str = ""
    profile: Profile = "normal"
    settle_seconds: int = Field(default=60, ge=0, le=3600)
    tolerance_seconds: int = Field(default=60, ge=0, le=3600)
    # Full mode only: a simulated operator approves L3 actions after this many seconds
    # (None = nobody approves, L3 actions expire). Recorded in the run config. ADR 0007, section 9.
    operator_approval_seconds: Annotated[int | None, Field(ge=0, le=3600)] = None
    isolation: Isolation = Field(default_factory=Isolation)
    scenarios: Annotated[list[Scenario], Field(min_length=1)]

    @model_validator(mode="after")
    def _unique_keys(self) -> "Plan":
        keys = [s.key for s in self.scenarios]
        dup = {k for k in keys if keys.count(k) > 1}
        if dup:
            raise ValueError(f"duplicate scenario keys: {sorted(dup)}")
        return self


def plan_sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load_plan(path: Path) -> tuple[Plan, str, str]:
    """(plan, raw text, sha256). Raises PlanError with a readable message."""
    try:
        raw = path.read_text()
        data: Any = yaml.safe_load(raw)
        return Plan.model_validate(data), raw, plan_sha256(raw)
    except OSError as e:
        raise PlanError(f"cannot read plan {path}: {e}") from e
    except yaml.YAMLError as e:
        raise PlanError(f"invalid YAML in {path}: {e}") from e
    except ValidationError as e:
        raise PlanError(f"invalid plan {path}:\n{e}") from e


def plan_from_text(raw: str) -> Plan:
    try:
        return Plan.model_validate(yaml.safe_load(raw))
    except (yaml.YAMLError, ValidationError) as e:
        raise PlanError(f"invalid stored plan: {e}") from e
