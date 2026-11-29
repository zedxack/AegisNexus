from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import in_check, uuid_pk

COMMAND_STATUSES = (
    "queued",
    "dispatched",
    "succeeded",
    "failed",
    "timed_out",
    "rejected_by_agent",
    "expired",
    "cancelled",
)
# Statuses an agent may report.
AGENT_RESULT_STATUSES = ("succeeded", "failed", "rejected_by_agent")
MAX_OUTPUT_BYTES = 8192


class Command(Base):
    """One typed action for an agent (ADR 0005). Delivery is at-most-once."""

    __tablename__ = "commands"
    __table_args__ = (
        CheckConstraint(in_check("status", COMMAND_STATUSES), name="ck_commands_status"),
        CheckConstraint("timeout_seconds BETWEEN 1 AND 3600", name="ck_commands_timeout"),
        CheckConstraint(
            f"octet_length(output) <= {MAX_OUTPUT_BYTES}", name="ck_commands_output_size"
        ),
        CheckConstraint(
            "status <> 'dispatched' OR lease_until IS NOT NULL", name="ck_commands_lease"
        ),
        Index("ix_commands_server_created", "server_id", text("created_at DESC")),
        Index("ix_commands_queued", "server_id", "id", postgresql_where=text("status = 'queued'")),
        Index(
            "uq_commands_one_dispatched_per_server",
            "server_id",
            unique=True,
            postgresql_where=text("status = 'dispatched'"),
        ),
    )

    id: Mapped[UUID] = uuid_pk()
    server_id: Mapped[UUID] = mapped_column(ForeignKey("servers.id"))
    action_id: Mapped[UUID | None] = mapped_column(ForeignKey("actions.id"))
    type: Mapped[str]
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    dry_run: Mapped[bool] = mapped_column(server_default=text("false"))
    timeout_seconds: Mapped[int]
    status: Mapped[str] = mapped_column(server_default="queued")
    created_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now() + interval '5 minutes'")
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_code: Mapped[int | None]
    output: Mapped[str | None]
    error: Mapped[str | None]
    result_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    late_result: Mapped[bool] = mapped_column(server_default=text("false"))
