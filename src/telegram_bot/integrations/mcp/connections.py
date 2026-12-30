import json

from datetime import datetime, timezone, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.models.oauth_connection import OAuthConnection

from telegram_bot.core.security import (
    decrypt_secret,
    encrypt_secret,
)

from telegram_bot.integrations.oauth.google import (
    refresh_google_token,
)

from telegram_bot.integrations.oauth.notion import (
    refresh_notion_token,
)


async def get_connection(
    db: AsyncSession,
    *,
    user_id: int,
    provider: str,
):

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

    credentials = json.loads(
        decrypt_secret(
            connection.encrypted_credentials
        )
    )

    if (
        connection.expires_at
        and connection.expires_at
        <= datetime.now(timezone.utc) + timedelta(minutes=2)
    ):

        refresh_token = credentials.get(
            "refresh_token"
        )

        if not refresh_token:
            connection.status = "reauthorization_required"
            await db.commit()

            raise ValueError(
                "Please reconnect this integration."
            )

        if provider == "google":

            new_tokens = await refresh_google_token(
                refresh_token
            )

        elif provider == "notion":

            # Load the persisted Notion OAuth
            # client registration and token endpoint.
            from telegram_bot.integrations.oauth.notion_registry import (
                get_notion_registration,
            )

            registration = await get_notion_registration(db)

            new_tokens = await refresh_notion_token(
                refresh_token=refresh_token,
                client_id=registration.client_id,
                token_endpoint=registration.token_endpoint,
            )

        else:
            raise ValueError("Unknown OAuth provider.")

        credentials["access_token"] = (
            new_tokens["access_token"]
        )

        credentials["refresh_token"] = (
            new_tokens.get("refresh_token")
            or refresh_token
        )

        connection.encrypted_credentials = encrypt_secret(
            json.dumps(credentials)
        )

        expires_in = new_tokens.get("expires_in")

        connection.expires_at = (
            datetime.now(timezone.utc)
            + timedelta(seconds=expires_in)
            if expires_in
            else None
        )

        await db.commit()

    return {
        "connection_id": connection.id,
        "access_token": credentials["access_token"],
        "account_email": connection.account_email,
        "workspace_name": connection.workspace_name,
        "scopes": connection.scopes,
    }