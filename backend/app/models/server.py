from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, text
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col, in_check, updated_at_col, uuid_pk

SERVER_STATUSES = ("unknown", "online", "offline", "maintenance")


class Server(Base):
    __tablename__ = "servers"
    __table_args__ = (
        CheckConstraint(in_check("status", SERVER_STATUSES), name="ck_servers_status"),
        Index("uq_servers_agent_token_hash", "agent_token_hash", unique=True),
    )

    id: Mapped[UUID] = uuid_pk()
    hostname: Mapped[str] = mapped_column(unique=True)
    display_name: Mapped[str | None]
    ip_address: Mapped[str | None] = mapped_column(INET)
    role: Mapped[str | None]  # web / db / file ...
    os_info: Mapped[str | None]
    agent_version: Mapped[str | None]
    agent_token_hash: Mapped[str]  # only a hash is stored, never the token itself
    status: Mapped[str] = mapped_column(server_default="unknown")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
