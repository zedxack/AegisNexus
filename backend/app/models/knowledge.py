"""Approved operator knowledge of the assistant (ADR 0011 T5, migration 0013)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import REAL, ForeignKey
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col


class AssistantKnowledge(Base):
    __tablename__ = "assistant_knowledge"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str]
    body: Mapped[str]
    source: Mapped[str]
    status: Mapped[str]
    created_by: Mapped[str]
    created_by_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at_col()
    approved_by: Mapped[str | None]
    approved_at: Mapped[datetime | None]
    retired_by: Mapped[str | None]
    retired_at: Mapped[datetime | None]
    origin_message_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL")
    )
    text_sha256: Mapped[str]
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(REAL))
    embed_model: Mapped[str | None]
