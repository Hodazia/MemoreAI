import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.core.security import hash_password, verify_password
from telegram_bot.models.telegram_session import TelegramSession
from telegram_bot.models.user import User

TELEGRAM_SESSION_DAYS = 30


async def get_user_by_username(db: AsyncSession, username: str) -> User | None:
    result = await db.execute(
        select(User).where(User.username == username)
    )
    return result.scalar_one_or_none()


def validate_credentials(username: str, password: str) -> str:
    """Validate and normalize credentials; raises ValueError on bad input."""
    username = (username or "").strip()
    if not (3 <= len(username) <= 50):
        raise ValueError("Username must be between 3 and 50 characters.")
    if not password or not (8 <= len(password) <= 128):
        raise ValueError("Password must be between 8 and 128 characters.")
    return username


async def register_user(
    db: AsyncSession,
    username: str,
    password: str,
) -> User:
    username = validate_credentials(username, password)

    existing_user = await get_user_by_username(db, username)
    if existing_user:
        raise ValueError("Username already exists")

    # Argon2 hashing is CPU-bound; run it off the event loop.
    password_hash = await asyncio.to_thread(hash_password, password)

    user = User(
        username=username,
        password_hash=password_hash,
    )

    db.add(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Username already exists") from exc

    await db.refresh(user)
    return user


async def authenticate_user(
    db: AsyncSession,
    username: str,
    password: str,
) -> User | None:
    username = (username or "").strip()
    if not username or not password:
        return None

    user = await get_user_by_username(db, username)
    if not user or not user.is_active:
        return None

    try:
        valid = await asyncio.to_thread(
            verify_password,
            password,
            user.password_hash,
        )
    except Exception:
        # Corrupted or unsupported hash format should never raise a 500.
        return None

    return user if valid else None


async def get_telegram_session(
    db: AsyncSession,
    telegram_user_id: int,
) -> TelegramSession | None:
    result = await db.execute(
        select(TelegramSession).where(
            TelegramSession.telegram_user_id == telegram_user_id
        )
    )

    session = result.scalar_one_or_none()
    if not session:
        return None

    now = datetime.now(timezone.utc)
    if session.expires_at is not None:
        expires_at = session.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < now:
            await db.delete(session)
            await db.commit()
            return None

    user = await db.get(User, session.user_id)
    if user is None or not user.is_active:
        await db.delete(session)
        await db.commit()
        return None

    return session


async def create_telegram_session(
    db: AsyncSession,
    telegram_user_id: int,
    user_id: int,
) -> TelegramSession:
    expires_at = datetime.now(timezone.utc) + timedelta(
        days=TELEGRAM_SESSION_DAYS
    )
    existing = await get_telegram_session(db, telegram_user_id)

    if existing:
        existing.user_id = user_id
        existing.expires_at = expires_at
        await db.commit()
        await db.refresh(existing)
        return existing

    session = TelegramSession(
        telegram_user_id=telegram_user_id,
        user_id=user_id,
        expires_at=expires_at,
    )
    db.add(session)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        # Another concurrent login created the row first: update it.
        existing = await get_telegram_session(db, telegram_user_id)
        if existing is not None:
            existing.user_id = user_id
            existing.expires_at = expires_at
            await db.commit()
            await db.refresh(existing)
            return existing
        raise

    await db.refresh(session)
    return session


async def logout_telegram_user(
    db: AsyncSession,
    telegram_user_id: int,
) -> None:
    session = await get_telegram_session(db, telegram_user_id)
    if session:
        await db.delete(session)
        await db.commit()
