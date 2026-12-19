"""deploy/rules/ml.yml -> validated Pydantic models. An invalid file makes the analyzer refuse to
start (same contract as static.yml / adaptive.yml)."""

import string
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.metric_catalog import METRIC_CATALOG

KEY_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
# ml_anomaly: value = anomaly score, threshold = model threshold, baseline unused (= 0),
#             top = explanation ("cpu.percent.mean +2.3, mem.percent.mean +1.9").
# disk_forecast: value = predicted seconds to the limit, threshold = horizon,
#                baseline = current used %, slope = %/hour.
MESSAGE_FIELDS = frozenset(
    {"server", "label", "value", "threshold", "baseline", "slope", "eta_min", "top", "for_seconds"}
)


class MlConfigError(Exception):
    pass


def _check_template(template: str) -> None:
    try:
        fields = {f for _, f, _, _ in string.Formatter().parse(template) if f}
    except ValueError as e:
        raise ValueError(f"message_uz is not a valid template: {e}") from e
    unknown = fields - MESSAGE_FIELDS
    if unknown:
        raise ValueError(
            f"message_uz uses unknown placeholder(s) {sorted(unknown)}; allowed: "
            f"{sorted(MESSAGE_FIELDS)}"
        )
    try:
        template.format(
            server="s", label="l", value=1.0, threshold=1.0, baseline=1.0, slope=1.0,
            eta_min=1.0, top="t", for_seconds=1,
        )  # fmt: skip
    except (ValueError, KeyError, IndexError) as e:
        raise ValueError(f"message_uz cannot be rendered: {e}") from e


class AnomalyConfig(BaseModel):
    """Isolation Forest detector (rule key `ml_anomaly`, detector `ml`)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    key: str = Field(default="ml_anomaly", pattern=KEY_PATTERN)
    severity: Literal["info", "warning", "critical"] = "warning"
    # Feature window (also stored in the model manifest: a model trained with another window or
    # feature set is refused).
    window_seconds: float = Field(default=120, ge=30, le=1800)
    min_rows: int = Field(default=6, ge=3)  # samples a window needs (agents report every 15 s)
    # Sustained-breach / hysteresis, exactly like static rules (window.trailing_run).
    for_seconds: int = Field(default=60, ge=15, le=3600)
    clear_for_seconds: int = Field(default=60, ge=0, le=3600)
    # Use this threshold instead of the one stored in the model manifest (None = manifest's).
    threshold_override: float | None = Field(default=None, gt=0, lt=1)
    # Use the node's stored validation-score quantile as the threshold (one of the manifest's
    # quantiles: 0.99 / 0.995 / 0.999) instead of the manifest's own threshold.
    threshold_quantile: float | None = None
    # Post-incident quiet window: no NEW ml_anomaly on a node while a non-ML alert on it is firing
    # or was resolved less than this many seconds ago (ADR 0009 section 13). 0 = off.
    quiet_after_seconds: int = Field(default=0, ge=0, le=3600)
    explain_top: int = Field(default=3, ge=1, le=10)
    message_uz: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> "AnomalyConfig":
        if self.threshold_quantile is not None and self.threshold_quantile not in (
            0.99,
            0.995,
            0.999,
        ):
            raise ValueError("threshold_quantile must be one of 0.99, 0.995, 0.999")
        if self.threshold_quantile is not None and self.threshold_override is not None:
            raise ValueError("threshold_quantile and threshold_override are exclusive")
        _check_template(self.message_uz)
        if self.min_rows > self.window_seconds / 15 + 1:
            raise ValueError("min_rows is more than a window can hold at a 15 s sample interval")
        return self


class ForecastConfig(BaseModel):
    """Disk-full forecast (rule key `disk_forecast`, detector `forecast`): Theil-Sen trend of
    disk.used_percent over the trailing window; alert when the predicted time to `limit_percent`
    is below `horizon_seconds`."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    key: str = Field(default="disk_forecast", pattern=KEY_PATTERN)
    metric: str = "disk.used_percent"
    label_glob: str = "*"
    severity: Literal["info", "warning", "critical"] = "warning"
    window_seconds: float = Field(default=600, ge=60, le=86400)
    min_points: int = Field(default=20, ge=5)
    limit_percent: float = Field(default=100, gt=0, le=100)  # "full"
    horizon_seconds: float = Field(default=3600, gt=0)
    min_slope_pph: float = Field(default=1.0, gt=0)  # %/hour: a flat or noisy disk never alerts
    min_used_percent: float = Field(default=20, ge=0, lt=100)
    min_positive_fraction: float = Field(default=0.9, gt=0.5, le=1)  # trend must be monotonic-ish
    for_seconds: int = Field(default=60, ge=15, le=3600)
    clear_for_seconds: int = Field(default=60, ge=0, le=3600)
    message_uz: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> "ForecastConfig":
        if self.metric not in METRIC_CATALOG:
            raise ValueError(f"unknown metric {self.metric!r}")
        if self.min_points > self.window_seconds / 15 + 1:
            raise ValueError("min_points is more than the window can hold at a 15 s interval")
        _check_template(self.message_uz)
        return self


class MlConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anomaly: AnomalyConfig | None = None
    forecast: ForecastConfig | None = None

    @model_validator(mode="after")
    def _distinct(self) -> "MlConfig":
        if self.anomaly and self.forecast and self.anomaly.key == self.forecast.key:
            raise ValueError("anomaly and forecast must have different keys")
        return self


def load_config(
    path: Path,
    reserved: frozenset[str] = frozenset(),
    *,
    anomaly: bool = True,
    forecast: bool = True,
) -> MlConfig:
    """Validate the requested detectors and their keys against the static/adaptive rules."""
    try:
        raw = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as e:
        raise MlConfigError(f"cannot read ML config {path}: {e}") from e
    if not isinstance(raw, dict) or "ml" not in raw:
        raise MlConfigError(f"{path}: top-level key `ml:` is missing")
    try:
        data = raw["ml"]
        if isinstance(data, dict):
            data = data.copy()
            if not anomaly:
                data.pop("anomaly", None)
            if not forecast:
                data.pop("forecast", None)
        cfg = MlConfig.model_validate(data)
    except ValidationError as e:
        raise MlConfigError(f"invalid ML config {path}:\n{e}") from e
    for d in (cfg.anomaly, cfg.forecast):
        if d is not None and d.key in reserved:
            raise MlConfigError(f"{path}: key {d.key!r} collides with a static/adaptive rule key")
    return cfg
