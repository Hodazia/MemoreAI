from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.models.oauth_connection import OAuthConnection

from telegram_bot.core.security import encrypt_secret


async def save_oauth_connection(
    db: AsyncSession,
    *,
    user_id: int,
    provider: str,
    token_data: dict,
    account_email: str | None = None,
    workspace_name: str | None = None,
    scopes: list[str] | None = None,
):

    result = await db.execute(
        select(OAuthConnection)
        .where(
            OAuthConnection.user_id == user_id,
            OAuthConnection.provider == provider,
        )
        .with_for_update()
    )

    connection = result.scalar_one_or_none()

    # Preserve existing refresh token if provider
    # does not return a replacement.
    existing_credentials = {}

    if connection:
        from telegram_bot.core.security import decrypt_secret

        existing_credentials = decrypt_secret(
            connection.encrypted_credentials
        )

        import json
        existing_credentials = json.loads(
            existing_credentials
        )

    credentials = {
        **existing_credentials,
        "access_token": token_data["access_token"],
        "refresh_token": (
            token_data.get("refresh_token")
            or existing_credentials.get("refresh_token")
        ),
        "token_type": token_data.get("token_type", "Bearer"),
    }

    encrypted = encrypt_secret(
        __import__("json").dumps(credentials)
    )

    expires_in = token_data.get("expires_in")

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(seconds=expires_in)
        if expires_in
        else None
    )

    if connection is None:

        connection = OAuthConnection(
            user_id=user_id,
            provider=provider,
            encrypted_credentials=encrypted,
            account_email=account_email,
            workspace_name=workspace_name,
            scopes=scopes or token_data.get("scope", "").split(),
            expires_at=expires_at,
            status="connected",
        )

        db.add(connection)

    else:

        connection.encrypted_credentials = encrypted
        connection.account_email = account_email or connection.account_email
        connection.workspace_name = workspace_name or connection.workspace_name
        connection.scopes = scopes or token_data.get("scope", "").split()
        connection.expires_at = expires_at
        connection.status = "connected"

    await db.commit()

    await db.refresh(connection)

    return connection