from datetime import datetime, timezone

from sqlalchemy import (
    String,
    DateTime,
    ForeignKey,
    JSON,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from telegram_bot.core.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class OAuthConnection(Base):

    __tablename__ = "oauth_connections"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "provider",
            name="uq_user_oauth_provider",
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    provider: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    account_email: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    workspace_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    encrypted_credentials: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    scopes: Mapped[list] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="connected",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )

    user = relationship(
        "User",
        back_populates="oauth_connections",
    )