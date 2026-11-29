from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import in_check, uuid_pk

NOTIFICATION_STATUSES = ("pending", "sent", "failed", "disabled")
NOTIFICATION_KINDS = (
    "incident_opened",
    "incident_escalated",
    "incident_resolved",
    # responder (ADR 0006)
    "action_done",
    "action_failed",
    "action_expired",
    "action_dry_run_failed",
    "circuit_breaker",
)


class Notification(Base):
    """Outbox: the analyzer writes rows, the notifier job delivers them (see ADR 0004)."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(in_check("status", NOTIFICATION_STATUSES), name="ck_notifications_status"),
    )

    id: Mapped[UUID] = uuid_pk()
    channel: Mapped[str]
    recipient: Mapped[str | None]
    kind: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    last_error: Mapped[str | None]
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
