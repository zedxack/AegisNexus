"""deploy/rules/adaptive.yml -> validated Pydantic models. An invalid file makes the analyzer
refuse to start (same contract as static.yml)."""

import string
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.metric_catalog import METRIC_CATALOG

# Fields a message_uz template may use. For ewma: baseline = expected value, threshold =
# baseline + k*sigma. For cusum: baseline = slow mean, threshold = h (score units). For flapping:
# value = transitions in the window, threshold = min_transitions, for_seconds = window.
MESSAGE_FIELDS = frozenset({"server", "label", "value", "baseline", "threshold", "for_seconds"})
KEY_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"


class AdaptiveConfigError(Exception):
    pass


class Seasonality(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Length of one cycle. Production: 86400 (24 h). Testbed: the loadgen "day"
    # (testbed/loadgen/loadgen.py PROFILES[...].period_s = 900); a test keeps the two in sync.
    period_seconds: float = Field(ge=60)
    buckets: int = Field(ge=4, le=288)
    min_bucket_samples: int = Field(default=3, ge=1)
    alpha_bucket: float = Field(default=0.2, gt=0, le=1)


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=KEY_PATTERN)
    enabled: bool = True
    metric: str
    label_glob: str = "*"
    severity: Literal["info", "warning", "critical"] = "warning"
    for_seconds: int = Field(default=0, ge=0, le=3600)
    clear_for_seconds: int = Field(ge=0, le=3600)
    message_uz: str = Field(min_length=1)

    @model_validator(mode="after")
    def _common(self) -> "_Base":
        if self.metric not in METRIC_CATALOG:
            raise ValueError(f"unknown metric {self.metric!r}")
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
            self.render("srv", "lbl", 1.0, 1.0, 1.0)
        except (ValueError, KeyError, IndexError) as e:
            raise ValueError(f"message_uz cannot be rendered: {e}") from e
        return self

    def render(
        self, server: str, label: str, value: float, baseline: float, threshold: float
    ) -> str:
        return self.message_uz.format(
            server=server,
            label=label,
            value=value,
            baseline=baseline,
            threshold=threshold,
            for_seconds=self.msg_window,
        )

    @property
    def msg_window(self) -> float:
        return self.for_seconds


class EwmaDetector(_Base):
    """Level shift: value > expected + k*sigma, sustained for_seconds."""

    kind: Literal["ewma"]
    k: float = Field(gt=0, le=20)
    alpha: float = Field(gt=0, le=1)
    min_sigma: float = Field(gt=0)  # sigma floor: a flat idle series must not alarm on noise
    min_value: float = 0.0  # absolute floor on the observed value
    min_delta: float = Field(default=0.0, ge=0)  # absolute floor on (value - expected)
    warmup_samples: int = Field(ge=1)
    seasonality: Seasonality | None = None

    @model_validator(mode="after")
    def _ewma(self) -> "EwmaDetector":
        if self.for_seconds <= 0:
            raise ValueError("for_seconds must be > 0 (a single sample is never an anomaly)")
        if self.metric == "service.up":
            raise ValueError("ewma is for numeric series; use kind: flapping for service.up")
        return self


class CusumDetector(_Base):
    """Slow drift: one-sided CUSUM on residuals standardised by a slowly adapting baseline."""

    kind: Literal["cusum"]
    alpha_slow: float = Field(gt=0, le=1)
    allowance: float = Field(gt=0)  # k_cusum: drift (in sigmas) tolerated without accumulation
    h: float = Field(gt=0)  # decision threshold on the CUSUM score
    min_sigma: float = Field(gt=0)
    min_value: float = 0.0
    warmup_samples: int = Field(ge=1)
    freeze_fraction: float = Field(default=0.5, gt=0, le=1)  # baseline frozen while S >= this*h
    cap_multiple: float = Field(default=3.0, ge=1)  # S is capped at cap_multiple*h (bounds decay)

    @model_validator(mode="after")
    def _cusum(self) -> "CusumDetector":
        if self.metric == "service.up":
            raise ValueError("cusum is for numeric series; use kind: flapping for service.up")
        return self


class FlappingDetector(_Base):
    """>= min_transitions up<->down flips of service.up inside window_seconds."""

    kind: Literal["flapping"]
    window_seconds: float = Field(gt=0, le=3600)
    min_transitions: int = Field(ge=2, le=100)

    @property
    def msg_window(self) -> float:
        return self.window_seconds

    @model_validator(mode="after")
    def _flap(self) -> "FlappingDetector":
        if self.metric != "service.up":
            raise ValueError("flapping works on service.up only")
        return self


Detector = Annotated[EwmaDetector | CusumDetector | FlappingDetector, Field(discriminator="kind")]


class AdaptiveConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A baseline normally freezes while its series is anomalous (anti-poisoning). After this long
    # in a row it is allowed to learn the new level ("new normal") so an alert cannot be stuck.
    max_freeze_seconds: float = Field(default=3600, ge=60)
    detectors: list[Detector] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_keys(self) -> "AdaptiveConfig":
        keys = [d.key for d in self.detectors]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise ValueError(f"duplicate detector key(s): {dupes}")
        return self

    def enabled(self) -> list[EwmaDetector | CusumDetector | FlappingDetector]:
        return [d for d in self.detectors if d.enabled]


def parse_config(text: str, static_keys: frozenset[str] = frozenset()) -> AdaptiveConfig:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise AdaptiveConfigError(f"invalid YAML: {e}") from e
    if not isinstance(raw, dict) or "adaptive" not in raw:
        raise AdaptiveConfigError("file must be a mapping with a top-level 'adaptive:' section")
    try:
        cfg = AdaptiveConfig.model_validate(raw["adaptive"])
    except ValidationError as e:
        raise AdaptiveConfigError(f"invalid adaptive config: {e}") from e
    clash = sorted(static_keys & {d.key for d in cfg.detectors})
    if clash:
        raise AdaptiveConfigError(f"detector key(s) collide with static rule keys: {clash}")
    return cfg


def load_config(path: Path, static_keys: frozenset[str] = frozenset()) -> AdaptiveConfig:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise AdaptiveConfigError(f"cannot read adaptive config {path}: {e}") from e
    return parse_config(text, static_keys)
