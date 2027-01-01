import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.core.security import decrypt_secret, encrypt_secret
from telegram_bot.integrations.oauth.google import refresh_google_token
from telegram_bot.integrations.oauth.notion import refresh_notion_token
from telegram_bot.models.oauth_connection import OAuthConnection


async def get_connection(
    db: AsyncSession,
    *,
    user_id: int,
    provider: str,
):
    """Return a usable OAuth connection for a user/provider, refreshing if needed.

    Returns None when no connected record exists. Marks the connection as
    requiring reauthorization when refresh is impossible.
    """
    result = await db.execute(
        select(OAuthConnection).where(
            OAuthConnection.user_id == user_id,
            OAuthConnection.provider == provider,
            OAuthConnection.status == "connected",
        )
    )
    connection = result.scalar_one_or_none()
    if not connection:
        return None

    try:
        credentials = json.loads(decrypt_secret(connection.encrypted_credentials))
    except Exception:
        connection.status = "reauthorization_required"
        await db.commit()
        return None

    access_token = credentials.get("access_token")
    refresh_token = credentials.get("refresh_token")

    needs_refresh = not access_token or (
        connection.expires_at
        and connection.expires_at <= datetime.now(timezone.utc) + timedelta(minutes=2)
    )

    if needs_refresh:
        if not refresh_token:
            connection.status = "reauthorization_required"
            await db.commit()
            return None

        try:
            if provider == "google":
                new_tokens = await refresh_google_token(refresh_token)
            elif provider == "notion":
                client_id = credentials.get("client_id")
                token_endpoint = credentials.get("token_endpoint")
                if not client_id or not token_endpoint:
                    raise ValueError(
                        "Notion OAuth connection is missing client registration metadata; reconnect required."
                    )
                new_tokens = await refresh_notion_token(
                    refresh_token=refresh_token,
                    client_id=client_id,
                    token_endpoint=token_endpoint,
                )
            else:
                raise ValueError(f"Unknown OAuth provider: {provider}")
        except Exception:
            # Keep the record but mark it unusable so the user can reconnect.
            connection.status = "reauthorization_required"
            await db.commit()
            return None

        credentials["access_token"] = new_tokens.get("access_token") or access_token
        credentials["refresh_token"] = new_tokens.get("refresh_token") or refresh_token
        if new_tokens.get("token_type"):
            credentials["token_type"] = new_tokens["token_type"]

        expires_in = new_tokens.get("expires_in")
        connection.encrypted_credentials = encrypt_secret(json.dumps(credentials))
        connection.expires_at = (
            datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
            if expires_in is not None
            else connection.expires_at
        )
        connection.status = "connected"
        await db.commit()

    return {
        "connection_id": connection.id,
        "access_token": credentials.get("access_token"),
        "account_email": connection.account_email,
        "workspace_name": connection.workspace_name,
        "scopes": connection.scopes or [],
        "provider": provider,
    }