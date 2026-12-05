from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Double, ForeignKey, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import in_check, updated_at_col, uuid_pk
from app.models.incident import SEVERITIES

DETECTORS = ("static", "adaptive", "ml", "forecast")
ALERT_STATES = ("firing", "resolved")


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(in_check("severity", SEVERITIES), name="ck_alerts_severity"),
        CheckConstraint(in_check("detector", DETECTORS), name="ck_alerts_detector"),
        CheckConstraint(in_check("state", ALERT_STATES), name="ck_alerts_state"),
        # Deduplication: at most one FIRING alert per fingerprint.
        Index(
            "uq_alerts_fingerprint_firing",
            "fingerprint",
            unique=True,
            postgresql_where=text("state = 'firing'"),
        ),
        Index("ix_alerts_server_id_started_at", "server_id", "started_at"),
        Index("ix_alerts_incident_id", "incident_id"),
    )

    id: Mapped[UUID] = uuid_pk()
    server_id: Mapped[UUID] = mapped_column(ForeignKey("servers.id"))
    rule_key: Mapped[str]
    metric: Mapped[str]
    label: Mapped[str] = mapped_column(server_default="")
    severity: Mapped[str]
    detector: Mapped[str]
    state: Mapped[str] = mapped_column(server_default="firing")
    message: Mapped[str]
    observed_value: Mapped[float] = mapped_column(Double)
    threshold_value: Mapped[float | None] = mapped_column(Double)
    fingerprint: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    first_breach_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    incident_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = updated_at_col()
