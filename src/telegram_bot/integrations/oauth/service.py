import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.core.security import decrypt_secret, encrypt_secret
from telegram_bot.models.oauth_connection import OAuthConnection


def _normalize_scopes(
    scopes: list[str] | None,
    token_data: dict,
    existing_scopes: list[str] | None = None,
) -> list[str]:
    # token_data["scope"] (when returned by the provider) is the authoritative
    # list of scopes granted to this token (Google returns all granted scopes
    # when include_granted_scopes=true).
    raw = token_data.get("scope") or token_data.get("scopes")
    parsed: list[str] = []
    if isinstance(raw, str):
        parsed = [s for s in raw.split() if s]
    elif isinstance(raw, list):
        parsed = [str(s) for s in raw if s]
    if parsed:
        return sorted(set(parsed))

    merged = set(existing_scopes or [])
    if scopes:
        merged.update(s for s in scopes if s)
    return sorted(merged)


async def save_oauth_connection(
    db: AsyncSession,
    *,
    user_id: int,
    provider: str,
    token_data: dict,
    account_email: str | None = None,
    workspace_name: str | None = None,
    scopes: list[str] | None = None,
    provider_metadata: dict | None = None,
):
    """Create or update an OAuth connection for a user/provider pair.

    Secrets (access/refresh tokens) are encrypted at rest. Existing refresh
    tokens are preserved when a refresh response omits them.
    """
    result = await db.execute(
        select(OAuthConnection)
        .where(
            OAuthConnection.user_id == user_id,
            OAuthConnection.provider == provider,
        )
        .with_for_update()
    )
    connection = result.scalar_one_or_none()

    existing_credentials: dict = {}
    existing_scopes: list[str] = []
    if connection:
        existing_scopes = list(connection.scopes or [])
        try:
            existing_credentials = json.loads(
                decrypt_secret(connection.encrypted_credentials)
            )
        except Exception:
            # Corrupted/rotated-key record: force a clean re-save.
            existing_credentials = {}

    credentials = {
        **existing_credentials,
        **(provider_metadata or {}),
        "access_token": token_data.get("access_token")
        or existing_credentials.get("access_token"),
        "refresh_token": (
            token_data.get("refresh_token")
            or existing_credentials.get("refresh_token")
        ),
        "token_type": token_data.get("token_type")
        or existing_credentials.get("token_type", "Bearer"),
    }
    if not credentials.get("access_token"):
        raise ValueError("OAuth token response did not include an access_token.")

    encrypted = encrypt_secret(json.dumps(credentials))
    expires_in = token_data.get("expires_in")
    expires_at = (
        datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
        if expires_in is not None
        else connection.expires_at if connection else None
    )
    normalized_scopes = _normalize_scopes(scopes, token_data, existing_scopes)

    if connection is None:
        connection = OAuthConnection(
            user_id=user_id,
            provider=provider,
            encrypted_credentials=encrypted,
            account_email=account_email,
            workspace_name=workspace_name,
            scopes=normalized_scopes,
            expires_at=expires_at,
            status="connected",
        )
        db.add(connection)
    else:
        connection.encrypted_credentials = encrypted
        connection.account_email = account_email or connection.account_email
        connection.workspace_name = workspace_name or connection.workspace_name
        connection.scopes = normalized_scopes or connection.scopes or []
        connection.expires_at = expires_at
        connection.status = "connected"

    await db.commit()
    await db.refresh(connection)
    return connection