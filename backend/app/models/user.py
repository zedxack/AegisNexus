from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models._common import created_at_col, in_check, uuid_pk

USER_ROLES = ("admin", "operator", "viewer")


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(in_check("role", USER_ROLES), name="ck_users_role"),)

    id: Mapped[UUID] = uuid_pk()
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    role: Mapped[str]
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = created_at_col()
