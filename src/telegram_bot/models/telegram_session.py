'''
what is this?
Telegram ID
      │
      ▼
TelegramSession
      │
      ▼
Application User

'''

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
    relationship,
)

from telegram_bot.core.database import Base


class TelegramSession(Base):

    __tablename__ = "telegram_sessions"

    __table_args__ = (
        UniqueConstraint(
            "telegram_user_id",
            name="uq_telegram_user_id",
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
    )

    telegram_user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    user = relationship(
        "User",
        back_populates="telegram_sessions",
    )