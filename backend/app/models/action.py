from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import in_check, updated_at_col, uuid_pk

ACTION_STATUSES = (
    "pending_approval",
    "approved",
    "rejected",
    "running",
    "succeeded",
    "failed",
    "rolled_back",
    "skipped",
    "expired",
)
TERMINAL_STATUSES = ("rejected", "succeeded", "failed", "rolled_back", "skipped", "expired")
ACTION_PHASES = ("dry_run", "approval", "steps", "post_check", "done")


class Action(Base):
    """One execution of a playbook (ADR 0006). `phase` is the persistent state machine of the
    responder; `status` is the externally visible outcome."""

    __tablename__ = "actions"
    __table_args__ = (
        CheckConstraint(in_check("status", ACTION_STATUSES), name="ck_actions_status"),
        CheckConstraint(in_check("phase", ACTION_PHASES), name="ck_actions_phase"),
        CheckConstraint(in_check("risk_level", ("L1", "L2", "L3")), name="ck_actions_risk_level"),
        Index("ix_actions_incident_id", "incident_id"),
        Index("ix_actions_server_id", "server_id"),
    )

    id: Mapped[UUID] = uuid_pk()
    incident_id: Mapped[UUID | None] = mapped_column(ForeignKey("incidents.id"))
    playbook_id: Mapped[UUID] = mapped_column(ForeignKey("playbooks.id"))
    server_id: Mapped[UUID] = mapped_column(ForeignKey("servers.id"))
    status: Mapped[str] = mapped_column(server_default="pending_approval")
    dry_run: Mapped[bool] = mapped_column(server_default=text("false"))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    post_check_passed: Mapped[bool | None]
    output: Mapped[str | None]
    error: Mapped[str | None]
    alert_id: Mapped[UUID | None] = mapped_column(ForeignKey("alerts.id"))
    risk_level: Mapped[str] = mapped_column(server_default="L1")
    playbook_version: Mapped[int] = mapped_column(server_default="1")
    phase: Mapped[str] = mapped_column(server_default="dry_run")
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    post_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    steps_issued: Mapped[int] = mapped_column(server_default="0")
    plan: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    reason: Mapped[str | None]
    approval_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_chat_id: Mapped[str | None]
    approval_message_id: Mapped[int | None] = mapped_column(BigInteger)
    approval_text: Mapped[str | None]
    approval_message_closed: Mapped[bool] = mapped_column(server_default=text("false"))
    decided_by: Mapped[str | None]
    steps_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    post_check_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_col()
