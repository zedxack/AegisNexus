from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import in_check, uuid_pk

ACTION_STATUSES = (
    "pending_approval",
    "approved",
    "rejected",
    "running",
    "succeeded",
    "failed",
    "rolled_back",
    "skipped",
)


class Action(Base):
    """One execution of a playbook."""

    __tablename__ = "actions"
    __table_args__ = (
        CheckConstraint(in_check("status", ACTION_STATUSES), name="ck_actions_status"),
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
