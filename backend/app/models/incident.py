from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col, in_check, updated_at_col, uuid_pk

SEVERITIES = ("info", "warning", "critical")
INCIDENT_STATUSES = ("open", "acknowledged", "mitigating", "resolved", "closed")


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(in_check("severity", SEVERITIES), name="ck_incidents_severity"),
        CheckConstraint(in_check("status", INCIDENT_STATUSES), name="ck_incidents_status"),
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
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
