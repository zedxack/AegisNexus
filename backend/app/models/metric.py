from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Double, ForeignKey, Index, PrimaryKeyConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MetricSample(Base):
    """Narrow time-series table, natively partitioned by day on ``ts`` (see ADR 0002).

    Partitions are managed by ``app.services.partitions``; there is no default partition,
    so an insert for a day without a partition fails loudly.
    """

    __tablename__ = "metric_samples"
    __table_args__ = (
        PrimaryKeyConstraint("server_id", "metric", "label", "ts"),
        Index("ix_metric_samples_ts", "ts"),
        {"postgresql_partition_by": "RANGE (ts)"},
    )

    server_id: Mapped[UUID] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metric: Mapped[str]  # cpu.percent, mem.percent, disk.used_percent, ...
    label: Mapped[str] = mapped_column(server_default="")  # mount point / interface / service
    value: Mapped[float] = mapped_column(Double)
