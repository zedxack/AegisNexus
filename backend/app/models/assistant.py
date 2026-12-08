"""Assistant tables (ADR 0011, migration 0010). The tools never write here: the orchestrator does,
with the application role; the assistant's own read-only role sees only `incident_embeddings`."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ARRAY, REAL, CheckConstraint, DateTime, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col, in_check, uuid_pk

PROPOSAL_STATUSES = ("pending", "accepted", "rejected", "expired")
MESSAGE_STATUSES = ("ok", "refused", "timeout", "error")


class AssistantSession(Base):
    __tablename__ = "assistant_sessions"
    __table_args__ = (
        CheckConstraint(in_check("role", ("viewer", "operator", "admin"))),
        CheckConstraint(in_check("channel", ("api", "cli", "telegram"))),
    )

    id: Mapped[UUID] = uuid_pk()
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    actor: Mapped[str]
    role: Mapped[str]
    channel: Mapped[str]
    created_at: Mapped[datetime] = created_at_col()
    last_activity_at: Mapped[datetime] = created_at_col()


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"
    __table_args__ = (
        CheckConstraint(in_check("role", ("user", "assistant"))),
        CheckConstraint(in_check("status", MESSAGE_STATUSES)),
    )

    id: Mapped[UUID] = uuid_pk()
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_sessions.id", ondelete="CASCADE")
    )
    role: Mapped[str]
    content: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="ok")
    citations: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    flags: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    steps: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    answer_sha256: Mapped[str | None]
    created_at: Mapped[datetime] = created_at_col()


class AssistantProposal(Base):
    __tablename__ = "assistant_proposals"
    __table_args__ = (CheckConstraint(in_check("status", PROPOSAL_STATUSES)),)

    id: Mapped[UUID] = uuid_pk()
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_sessions.id", ondelete="CASCADE")
    )
    message_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL")
    )
    requested_by: Mapped[str]
    playbook_key: Mapped[str]
    hostname: Mapped[str]
    server_id: Mapped[UUID] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"))
    alert_id: Mapped[UUID | None] = mapped_column(ForeignKey("alerts.id", ondelete="SET NULL"))
    reason: Mapped[str]
    citations: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(server_default="pending")
    outcome: Mapped[str | None]
    action_id: Mapped[UUID | None] = mapped_column(ForeignKey("actions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = created_at_col()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AssistantFeedback(Base):
    __tablename__ = "assistant_feedback"
    __table_args__ = (
        CheckConstraint(in_check("rating", ("up", "down"))),
        UniqueConstraint("message_id", "actor"),
    )

    id: Mapped[UUID] = uuid_pk()
    message_id: Mapped[UUID] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="CASCADE")
    )
    actor: Mapped[str]
    rating: Mapped[str]
    correction: Mapped[str | None]
    created_at: Mapped[datetime] = created_at_col()


class IncidentEmbedding(Base):
    __tablename__ = "incident_embeddings"
    __table_args__ = (CheckConstraint("cardinality(vec) = dim", name="ck_incident_embeddings_dim"),)

    incident_id: Mapped[UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(primary_key=True)
    dim: Mapped[int]
    vec: Mapped[list[float]] = mapped_column(ARRAY(REAL))
    text_sha256: Mapped[str]
    created_at: Mapped[datetime] = created_at_col()
