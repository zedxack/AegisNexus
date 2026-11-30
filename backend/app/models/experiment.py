from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import in_check, uuid_pk

RUN_MODES = ("detection", "full")
RUN_STATUSES = ("running", "completed", "failed", "interrupted")
INJECTION_STATUSES = ("pending", "running", "done", "failed", "aborted")


class ExperimentRun(Base):
    """One execution of an experiment plan (ADR 0007)."""

    __tablename__ = "experiment_runs"
    __table_args__ = (
        CheckConstraint(in_check("mode", RUN_MODES), name="ck_experiment_runs_mode"),
        CheckConstraint(in_check("status", RUN_STATUSES), name="ck_experiment_runs_status"),
    )

    id: Mapped[UUID] = uuid_pk()
    name: Mapped[str]
    mode: Mapped[str]
    plan_sha256: Mapped[str]
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(server_default="running")
    notes: Mapped[str | None]


class FaultInjection(Base):
    """Ground truth: what was injected where and when. `kind = none` is a negative scenario."""

    __tablename__ = "fault_injections"
    __table_args__ = (
        CheckConstraint(in_check("status", INJECTION_STATUSES), name="ck_fault_injections_status"),
        UniqueConstraint("run_id", "seq", name="uq_fault_injections_run_seq"),
        Index("ix_fault_injections_run_id_status", "run_id", "status"),
    )

    id: Mapped[UUID] = uuid_pk()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("experiment_runs.id", ondelete="CASCADE"))
    seq: Mapped[int]
    scenario_key: Mapped[str]
    repetition: Mapped[int]
    node: Mapped[str]
    kind: Mapped[str]
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    subtle: Mapped[bool] = mapped_column(server_default=text("false"))
    duration_seconds: Mapped[int]
    injected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expected_rules: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(server_default="pending")
    error: Mapped[str | None]
