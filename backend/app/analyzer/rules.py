"""Static rule definitions: YAML -> validated Pydantic models. Invalid file = analyzer refuses to
start (RulesError)."""

import operator
import string
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.core.metric_catalog import METRIC_CATALOG

# Fields a message_uz template may use.
MESSAGE_FIELDS = frozenset({"server", "label", "value", "threshold", "for_seconds"})
HEARTBEAT_RULE_KEY = "server_offline"  # built-in, cannot be redefined in YAML

OPS: dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
}


class RulesError(Exception):
    pass


class StaticRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    metric: str
    label_glob: str = "*"
    op: Literal[">", ">=", "<", "<=", "=="]
    threshold: float
    for_seconds: int = Field(gt=0, le=3600)
    severity: Literal["info", "warning", "critical"]
    clear_for_seconds: int = Field(ge=0, le=3600)
    message_uz: str = Field(min_length=1)

    @field_validator("metric")
    @classmethod
    def _known_metric(cls, v: str) -> str:
        if v not in METRIC_CATALOG:
            raise ValueError(f"unknown metric {v!r}")
        return v

    @field_validator("key")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v == HEARTBEAT_RULE_KEY:
            raise ValueError(f"{v!r} is a built-in rule and cannot be defined in YAML")
        return v

    @model_validator(mode="after")
    def _template_ok(self) -> "StaticRule":
        try:
            fields = {f for _, f, _, _ in string.Formatter().parse(self.message_uz) if f}
        except ValueError as e:
            raise ValueError(f"message_uz is not a valid template: {e}") from e
        unknown = fields - MESSAGE_FIELDS
        if unknown:
            raise ValueError(
                f"message_uz uses unknown placeholder(s) {sorted(unknown)}; "
                f"allowed: {sorted(MESSAGE_FIELDS)}"
            )
        try:
            self.render("srv", "lbl", 1.0)
        except (ValueError, KeyError, IndexError) as e:
            raise ValueError(f"message_uz cannot be rendered: {e}") from e
        return self

    def breaches(self, value: float) -> bool:
        return OPS[self.op](value, self.threshold)

    def render(self, server: str, label: str, value: float) -> str:
        return self.message_uz.format(
            server=server,
            label=label,
            value=value,
            threshold=self.threshold,
            for_seconds=self.for_seconds,
        )


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[StaticRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_keys(self) -> "RuleSet":
        keys = [r.key for r in self.rules]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise ValueError(f"duplicate rule key(s): {dupes}")
        return self


def parse_rules(text: str) -> list[StaticRule]:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise RulesError(f"invalid YAML: {e}") from e
    if not isinstance(raw, dict):
        raise RulesError("rules file must be a mapping with a top-level 'rules:' list")
    try:
        return RuleSet.model_validate(raw).rules
    except ValidationError as e:
        raise RulesError(f"invalid rules: {e}") from e


def load_rules(path: Path) -> list[StaticRule]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise RulesError(f"cannot read rules file {path}: {e}") from e
    return parse_rules(text)
