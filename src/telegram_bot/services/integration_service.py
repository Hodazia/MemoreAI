from sqlalchemy import select

from telegram_bot.integrations.oauth.google import (
    GOOGLE_SCOPES,
    build_google_authorization_url,
)
from telegram_bot.integrations.oauth.notion import (
    build_notion_authorization_url,
    discover_notion_oauth,
    generate_pkce,
    register_notion_client,
)
from telegram_bot.integrations.oauth.state import (
    create_oauth_state,
    hash_state,
)
from telegram_bot.models.oauth_connection import OAuthConnection
from telegram_bot.models.oauth_state import OAuthState

SUPPORTED_INTEGRATIONS = ("gmail", "calendar", "notion")
PROVIDER_BY_INTEGRATION = {
    "gmail": "google",
    "calendar": "google",
    "notion": "notion",
}


def normalize_integration(name: str | None) -> str | None:
    value = (name or "").strip().lower()
    return value if value in SUPPORTED_INTEGRATIONS else None


async def start_google_connection(db, *, user_id: int, service: str) -> str:
    state = await create_oauth_state(
        db,
        user_id=user_id,
        provider="google",
        metadata={"service": service, "scopes": GOOGLE_SCOPES.get(service, [])},
    )
    return build_google_authorization_url(state=state, service=service)


async def start_notion_connection(db, *, user_id: int) -> str:
    _resource, metadata = await discover_notion_oauth()
    registration = await register_notion_client(metadata)
    verifier, challenge = generate_pkce()

    state = await create_oauth_state(
        db,
        user_id=user_id,
        provider="notion",
        pkce_verifier=verifier,
        metadata={
            "client_id": registration["client_id"],
            "token_endpoint": metadata["token_endpoint"],
            "authorization_endpoint": metadata["authorization_endpoint"],
        },
    )

    # Persist registration details in the one-time state record so callback can
    # exchange the code and later refresh tokens for this same connection.
    result = await db.execute(
        select(OAuthState).where(OAuthState.state_hash == hash_state(state))
    )
    record = result.scalar_one()
    record.state_metadata = {
        **(record.state_metadata or {}),
        "client_id": registration["client_id"],
        "token_endpoint": metadata["token_endpoint"],
        "authorization_endpoint": metadata["authorization_endpoint"],
    }
    await db.commit()

    return build_notion_authorization_url(
        client_id=registration["client_id"],
        state=state,
        code_challenge=challenge,
        authorization_endpoint=metadata["authorization_endpoint"],
    )


async def list_user_connections(db, *, user_id: int) -> list[OAuthConnection]:
    result = await db.execute(
        select(OAuthConnection)
        .where(OAuthConnection.user_id == user_id)
        .order_by(OAuthConnection.provider.asc())
    )
    return list(result.scalars().all())


async def disconnect_user_integration(
    db,
    *,
    user_id: int,
    integration: str,
) -> bool:
    provider = PROVIDER_BY_INTEGRATION[integration]
    result = await db.execute(
        select(OAuthConnection).where(
            OAuthConnection.user_id == user_id,
            OAuthConnection.provider == provider,
        )
    )
    connection = result.scalar_one_or_none()
    if connection is None:
        return False

    await db.delete(connection)
    await db.commit()
    return True
