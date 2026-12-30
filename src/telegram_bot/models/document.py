
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    String,
    Text,
    CheckConstraint,
    Index,
    func,
)
from sqlalchemy.orm import (
    Mapped,
    mapped_column,
    relationship,
)

from telegram_bot.core.database import Base


class Document(Base):

    __tablename__ = "documents"

    __table_args__ = (
        CheckConstraint(
            "status IN "
            "('uploaded', 'processing', 'indexed', "
            "'failed', 'deleting', 'deleted')",
            name="ck_document_status",
        ),
        Index(
            "ix_documents_user_status",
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
        index=True,
    )

    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    stored_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    # S3 object key, not a local filesystem path.
    # identifies the exact object
    s3_key: Mapped[str] = mapped_column(
        String(1024),
        unique=True,
        nullable=False,
    )
    # s3_key is not a public URL. we Keep the bucket private and use authorized backend access or short-lived presigned URLs.

    # identifies the bucket,
    s3_bucket: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    file_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    # Records MIME type
    content_type: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    file_size: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    # tracks ingestion lifecycle 
    status: Mapped[str] = mapped_column(
        String(30),
        default="uploaded",
        nullable=False,
        index=True,
    )

    # stores ingestion failure information
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # no of successfully indexed chunks
    chunks_count: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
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
        back_populates="documents",
    )
