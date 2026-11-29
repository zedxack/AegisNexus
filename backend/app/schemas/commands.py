from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class LeasedCommand(BaseModel):
    id: UUID
    type: str
    params: dict[str, Any]
    dry_run: bool
    timeout_seconds: int
    lease_until: datetime


class PollResponse(BaseModel):
    command: LeasedCommand | None = None


class ResultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["succeeded", "failed", "rejected_by_agent"]
    exit_code: Annotated[int | None, Field(ge=-255, le=255)] = None
    # Generous input cap; the backend truncates to 8 KiB (the agent already does too).
    output: Annotated[str | None, Field(max_length=200_000)] = None
    error: Annotated[str | None, Field(max_length=20_000)] = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ResultResponse(BaseModel):
    recorded: bool  # False = duplicate delivery, nothing changed
    status: str
    late: bool = False
