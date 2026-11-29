from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col, in_check, updated_at_col, uuid_pk

RISK_LEVELS = ("L1", "L2", "L3")


class Playbook(Base):
    """Registry row synced from YAML playbook files (sync logic arrives in a later stage)."""

    __tablename__ = "playbooks"
    __table_args__ = (
        CheckConstraint(in_check("risk_level", RISK_LEVELS), name="ck_playbooks_risk_level"),
    )

    id: Mapped[UUID] = uuid_pk()
    key: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    description: Mapped[str | None]
    risk_level: Mapped[str]
    version: Mapped[int] = mapped_column(server_default="1")
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source_sha256: Mapped[str]
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
