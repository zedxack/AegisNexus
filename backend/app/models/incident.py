from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col, in_check, updated_at_col, uuid_pk

SEVERITIES = ("info", "warning", "critical")
OPEN_STATUSES = ("open", "acknowledged", "mitigating")
INCIDENT_STATUSES = ("open", "acknowledged", "mitigating", "resolved", "closed")


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(in_check("severity", SEVERITIES), name="ck_incidents_severity"),
        CheckConstraint(in_check("status", INCIDENT_STATUSES), name="ck_incidents_status"),
        Index(
            "uq_incidents_one_open_per_server",
            "server_id",
            unique=True,
            postgresql_where=text("status IN ('open', 'acknowledged', 'mitigating')"),
        ),
    )

    id: Mapped[UUID] = uuid_pk()
    server_id: Mapped[UUID] = mapped_column(ForeignKey("servers.id"))
    title: Mapped[str]
    severity: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="open")
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    root_cause: Mapped[str | None]
    # "Watch only" (ADR 0010): the responder creates no new action for this server until then.
    watch_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
