from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    String,
    JSON,
    Index,
    func,
)
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
    relationship,
)

from telegram_bot.core.database import Base


class Approval(Base):
    """Pending human-approved action bound to an immutable server-side payload.

    Approval callbacks must execute ONLY the immutable tool name and arguments
    stored server-side in this row's `payload` (plus its stored `request_state`
    and validated choice index). Never execute a tool payload or arguments
    supplied by the Telegram user/callback input, and always verify that the
    approving user matches `user_id`.
    """

    __tablename__ = "approvals"

    __table_args__ = (
        Index(
            "ix_approvals_user_status",
            "user_id",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
        index=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    action_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    payload: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="pending",
        nullable=False,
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

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    user = relationship(
        "User",
        back_populates="approvals",
    )

'''
payload, 
{
    "recipient": "someone@example.com",
    "subject": "Meeting update",
    "body": "Let's reschedule our meeting."
}

The agent proposes the action, the user approves it, and only then does the application execute the corresponding MCP tool.
The approval must be tied to a user and an immutable action payload. Don't allow an approval callback to execute 
an arbitrary payload supplied by the Telegram user.


'''