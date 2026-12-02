"""Playbook definitions: YAML -> validated Pydantic models -> `playbooks` table (ADR 0006).

Safety properties enforced HERE, at load time (an invalid file = the responder refuses to start):
* a step is a registered command type with parameters that pass the same strict validation as
  every other command (no shell, no free-form command text);
* templating is a plain substitution of exactly two tokens, ``{label}`` and ``{hostname}``; there
  are no expressions, no format specs, no attribute access. A substituted value is DATA: it goes
  through the command parameter validation afterwards, so ``nginx; reboot`` is rejected, not run;
* risk floor per command type (kill => L3, cleanup => L2) so a destructive step cannot be put
  in an auto-run (L1) playbook by mistake.
"""

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.analyzer.rules import OPS
from app.core.metric_catalog import METRIC_CATALOG
from app.services.command_types import CommandValidationError, validate_command

log = logging.getLogger("aegisnexus.responder")
TEMPLATE_FIELDS = frozenset({"label", "hostname"})
_TOKEN = re.compile(r"\{([^{}]*)\}")
SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
RISK_RANK = {"L1": 1, "L2": 2, "L3": 3}
# Minimal risk level per command type: destructive steps must not run without a human.
RISK_FLOOR = {
    "diagnostics.collect": "L1",
    "service.restart": "L1",
    "disk.cleanup": "L2",
    "process.kill_top": "L3",
}
# Alerts from statistical detectors (alerts.detector != 'static') may only trigger playbooks whose
# every step is in this set: a false positive must never cause a destructive action (ADR 0008).
STATISTICAL_SAFE_STEPS = frozenset({"diagnostics.collect"})
STATISTICAL_DETECTORS = frozenset({"adaptive", "ml", "forecast"})
# Stand-ins used to validate templated params at load time (a label may be a name or a path).
SAMPLE_VALUES = ("x", "/x")

Scalar = str | int | float | bool


class PlaybookError(Exception):
    pass


def _check_template(value: str, where: str) -> None:
    stripped = _TOKEN.sub("", value)
    if "{" in stripped or "}" in stripped:
        raise ValueError(f"{where}: unbalanced braces in {value!r}")
    for m in _TOKEN.finditer(value):
        if m.group(1) not in TEMPLATE_FIELDS:
            raise ValueError(
                f"{where}: unknown placeholder {{{m.group(1)}}}; allowed: "
                f"{sorted('{' + f + '}' for f in TEMPLATE_FIELDS)}"
            )


def render_template(value: str, *, label: str, hostname: str) -> str:
    """Substitute the two allowed tokens. Substituted text is never re-scanned."""
    return _TOKEN.sub(lambda m: {"label": label, "hostname": hostname}[m.group(1)], value)


class Trigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_keys: list[str] = Field(default_factory=list)  # empty = any rule
    label_glob: str | list[str] = "*"  # one fnmatch pattern or a list (any may match)
    min_severity: Literal["info", "warning", "critical"] = "info"

    @property
    def label_globs(self) -> list[str]:
        return [self.label_glob] if isinstance(self.label_glob, str) else self.label_glob

    def matches(self, rule_key: str, label: str, severity: str) -> bool:
        return (
            (not self.rule_keys or rule_key in self.rule_keys)
            and any(fnmatchcase(label, g) for g in self.label_globs)
            and SEVERITY_RANK[severity] >= SEVERITY_RANK[self.min_severity]
        )


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    params: dict[str, Scalar] = Field(default_factory=dict)

    def render(self, *, label: str, hostname: str) -> dict[str, Any]:
        params = {
            k: render_template(v, label=label, hostname=hostname) if isinstance(v, str) else v
            for k, v in self.params.items()
        }
        return {"type": self.type, "params": params}


class MetricExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str
    label: str = ""  # may use {label}
    op: Literal[">", ">=", "<", "<=", "=="]
    value: float
    for_seconds: int = Field(ge=0, le=3600)

    @model_validator(mode="after")
    def _ok(self) -> "MetricExpect":
        if self.metric not in METRIC_CATALOG:
            raise ValueError(f"unknown metric {self.metric!r}")
        _check_template(self.label, "post_check.expect.label")
        return self

    def holds(self, value: float) -> bool:
        return OPS[self.op](value, self.value)


class PostCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    within_seconds: int = Field(ge=1, le=3600)
    expect: Literal["alert_resolved"] | MetricExpect

    @model_validator(mode="after")
    def _satisfiable(self) -> "PostCheck":
        # The metric must hold for for_seconds AND at least one more sample (15 s) must arrive.
        if isinstance(self.expect, MetricExpect) and (
            self.expect.for_seconds + 15 >= self.within_seconds
        ):
            raise ValueError(
                "post_check can never pass: expect.for_seconds + 15 s (one sample) must be "
                "smaller than within_seconds"
            )
        return self


class Playbook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    risk_level: Literal["L1", "L2", "L3"]
    enabled: bool = True
    trigger: Trigger
    applies_to_roles: list[str] = Field(default_factory=list)  # empty = every role
    steps: Annotated[list[Step], Field(min_length=1, max_length=5)]
    post_check: PostCheck | None = None
    cooldown_seconds: int = Field(ge=0, le=86400)
    max_runs_per_hour: int = Field(ge=1, le=100)
    approval_timeout_seconds: int | None = Field(default=None, ge=30, le=86400)  # L3 only

    @model_validator(mode="after")
    def _consistent(self) -> "Playbook":
        for i, step in enumerate(self.steps):
            where = f"steps[{i}] ({step.type})"
            for k, v in step.params.items():
                if isinstance(v, str):
                    _check_template(v, f"{where}.params.{k}")
            floor = RISK_FLOOR.get(step.type)
            if floor is not None and RISK_RANK[self.risk_level] < RISK_RANK[floor]:
                raise ValueError(
                    f"{where} needs risk level >= {floor}, playbook is {self.risk_level}"
                )
            self._validate_step_params(step, where)
        if self.risk_level == "L3":
            if self.approval_timeout_seconds is None:
                raise ValueError("L3 playbook needs approval_timeout_seconds")
        elif self.approval_timeout_seconds is not None:
            raise ValueError("approval_timeout_seconds is only meaningful for L3")
        return self

    @staticmethod
    def _validate_step_params(step: Step, where: str) -> None:
        errors: list[str] = []
        for sample in SAMPLE_VALUES:
            try:
                validate_command(step.type, step.render(label=sample, hostname="host")["params"])
                return
            except CommandValidationError as e:
                errors.append(str(e))
        raise ValueError(f"{where}: {errors[0]}")

    @property
    def statistically_safe(self) -> bool:
        """True when every step is safe to run on a statistical (possibly false) alert."""
        return all(step.type in STATISTICAL_SAFE_STEPS for step in self.steps)

    def applies_to(self, role: str | None) -> bool:
        return not self.applies_to_roles or (role is not None and role in self.applies_to_roles)

    def render_steps(self, *, label: str, hostname: str) -> list[dict[str, Any]]:
        return [s.render(label=label, hostname=hostname) for s in self.steps]

    def render_post_check(self, *, label: str, hostname: str) -> dict[str, Any] | None:
        if self.post_check is None:
            return None
        pc = self.post_check.model_dump()
        if isinstance(self.post_check.expect, MetricExpect):
            pc["expect"]["label"] = render_template(
                self.post_check.expect.label, label=label, hostname=hostname
            )
        return pc


@dataclass(frozen=True)
class LoadedPlaybook:
    playbook: Playbook
    sha256: str
    path: Path


def load_playbooks(directory: Path) -> list[LoadedPlaybook]:
    """Every *.yml in `directory`. Raises PlaybookError on the first invalid file."""
    if not directory.is_dir():
        raise PlaybookError(f"playbooks directory {directory} does not exist")
    loaded: list[LoadedPlaybook] = []
    seen: dict[str, Path] = {}
    for path in sorted(directory.glob("*.yml")):
        raw = path.read_bytes()
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as e:
            raise PlaybookError(f"{path.name}: invalid YAML: {e}") from e
        if not isinstance(data, dict):
            raise PlaybookError(f"{path.name}: must be a mapping")
        try:
            pb = Playbook.model_validate(data)
        except ValidationError as e:
            raise PlaybookError(f"{path.name}: {e}") from e
        if pb.key in seen:
            raise PlaybookError(
                f"{path.name}: duplicate key {pb.key!r} (also in {seen[pb.key].name})"
            )
        seen[pb.key] = path
        loaded.append(LoadedPlaybook(pb, hashlib.sha256(raw).hexdigest(), path))
    if not loaded:
        raise PlaybookError(f"no *.yml playbooks found in {directory}")
    return loaded


async def _audit(conn: AsyncConnection, action: str, key: str, details: dict[str, Any]) -> None:
    await conn.execute(
        text(
            "INSERT INTO audit_logs (actor_type, actor_id, action, entity_type, entity_id, "
            "details) VALUES ('system', 'responder', :a, 'playbook', :k, CAST(:d AS jsonb))"
        ),
        {"a": action, "k": key, "d": json.dumps(details, default=str)},
    )


async def sync_playbooks(conn: AsyncConnection, loaded: list[LoadedPlaybook]) -> dict[str, str]:
    """Make the `playbooks` table match the files. Returns {key: created|updated|unchanged|removed}.

    * new key           -> INSERT (version 1, enabled as in the file)
    * changed sha256    -> UPDATE definition, version += 1, enabled as in the file
    * unchanged sha256  -> untouched (a CLI enable/disable survives restarts)
    * row without file  -> disabled (it can never trigger again), audit `playbook.removed`
    """
    result: dict[str, str] = {}
    existing = {
        r.key: r
        for r in await conn.execute(
            text("SELECT id, key, version, source_sha256, enabled FROM playbooks")
        )
    }
    for lp in loaded:
        pb = lp.playbook
        definition = json.dumps(pb.model_dump(mode="json"))
        row = existing.get(pb.key)
        if row is None:
            await conn.execute(
                text(
                    "INSERT INTO playbooks (key, name, description, risk_level, version, "
                    "definition, source_sha256, enabled) VALUES (:k, :n, :d, :r, 1, "
                    "CAST(:def AS jsonb), :sha, :en)"
                ),
                {"k": pb.key, "n": pb.name, "d": pb.description, "r": pb.risk_level,
                 "def": definition, "sha": lp.sha256, "en": pb.enabled},
            )  # fmt: skip
            await _audit(conn, "playbook.created", pb.key,
                         {"version": 1, "sha256": lp.sha256, "risk": pb.risk_level})  # fmt: skip
            result[pb.key] = "created"
        elif row.source_sha256 != lp.sha256:
            await conn.execute(
                text(
                    "UPDATE playbooks SET name = :n, description = :d, risk_level = :r, "
                    "definition = CAST(:def AS jsonb), source_sha256 = :sha, enabled = :en, "
                    "version = version + 1, updated_at = now() WHERE id = :id"
                ),
                {"n": pb.name, "d": pb.description, "r": pb.risk_level, "def": definition,
                 "sha": lp.sha256, "en": pb.enabled, "id": row.id},
            )  # fmt: skip
            await _audit(conn, "playbook.updated", pb.key,
                         {"version": row.version + 1, "old_sha256": row.source_sha256,
                          "sha256": lp.sha256, "risk": pb.risk_level})  # fmt: skip
            result[pb.key] = "updated"
        else:
            result[pb.key] = "unchanged"
    file_keys = {lp.playbook.key for lp in loaded}
    for key, row in existing.items():
        if key not in file_keys:
            if row.enabled:
                await conn.execute(
                    text("UPDATE playbooks SET enabled = false, updated_at = now() WHERE id = :id"),
                    {"id": row.id},
                )
                await _audit(conn, "playbook.removed", key, {"reason": "file no longer present"})
            result[key] = "removed"
    return result


@dataclass(frozen=True)
class DbPlaybook:
    id: UUID
    version: int
    playbook: Playbook


async def enabled_playbooks(conn: AsyncConnection) -> list[DbPlaybook]:
    rows = await conn.execute(
        text("SELECT id, version, definition FROM playbooks WHERE enabled ORDER BY key")
    )
    out: list[DbPlaybook] = []
    for r in rows:
        try:
            out.append(DbPlaybook(r.id, r.version, Playbook.model_validate(r.definition)))
        except ValidationError:
            log.error("playbook row %s has an invalid stored definition; ignoring it", r.id)
    return out
