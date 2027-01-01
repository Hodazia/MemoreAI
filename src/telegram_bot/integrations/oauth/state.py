import hashlib
import secrets

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telegram_bot.models.oauth_state import OAuthState
from telegram_bot.core.security import encrypt_secret

def hash_state(state:str) -> str:
    return hashlib.sha256(
        state.encode()
    ).hexdigest()


async def create_oauth_state(
    db: AsyncSession,
    *,
    user_id: int,
    provider: str,
    pkce_verifier: str | None = None,
    metadata: dict | None = None,
):
    raw_state = secrets.token_urlsafe(32)
    record = OAuthState(
        user_id=user_id,
        provider=provider,
        state_hash=hash_state(raw_state),
        encrypted_pkce_verifier=(
            encrypt_secret(pkce_verifier) if pkce_verifier else None
        ),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        state_metadata=metadata,
    )
    db.add(record)
    await db.commit()
    return raw_state


async def consume_oauth_state(
    db: AsyncSession,
    *,
    raw_state: str,
    expected_provider: str,
):

    result = await db.execute(
        select(OAuthState)
        .where(
            OAuthState.state_hash == hash_state(raw_state),
            OAuthState.provider == expected_provider,
            OAuthState.consumed_at.is_(None),
            OAuthState.expires_at > datetime.now(timezone.utc),
        )
        .with_for_update()
    )

    record = result.scalar_one_or_none()

    if not record:
        raise ValueError(
            "Invalid or expired OAuth state."
        )

    record.consumed_at = datetime.now(timezone.utc)

    await db.commit()

    return record