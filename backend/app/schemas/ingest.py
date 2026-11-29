from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.core.metric_catalog import METRIC_CATALOG

MAX_SAMPLES_PER_BATCH = 1000


class SampleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ts: AwareDatetime
    metric: str = Field(max_length=100)
    label: str = Field(default="", max_length=255)
    value: float = Field(allow_inf_nan=False)

    @field_validator("metric")
    @classmethod
    def _known_metric(cls, v: str) -> str:
        if v not in METRIC_CATALOG:
            raise ValueError(f"unknown metric {v!r}")
        return v


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str = Field(min_length=1, max_length=255)
    agent_version: str = Field(max_length=64)
    sent_at: AwareDatetime
    samples: list[SampleIn] = Field(max_length=MAX_SAMPLES_PER_BATCH)


class IngestResponse(BaseModel):
    accepted: int
    duplicates: int
    # Samples skipped because their ts is outside [now-24h, now+120s]; reason -> count.
    rejected: int = 0
    rejected_reasons: dict[str, int] = {}
    # now - sent_at on the backend; positive = agent clock is behind. Timestamps are NOT shifted.
    skew_seconds: float
    skew_warning: bool
