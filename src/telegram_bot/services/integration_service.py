from telegram_bot.integrations.oauth.state import (
    create_oauth_state,
)

from telegram_bot.integrations.oauth.google import (
    build_google_authorization_url,
)

from telegram_bot.integrations.oauth.notion import (
    discover_notion_oauth,
    register_notion_client,
    generate_pkce,
    build_notion_authorization_url,
)


async def start_google_connection(
    db,
    *,
    user_id: int,
    service: str,
):

    state = await create_oauth_state(
        db,
        user_id=user_id,
        provider="google",
    )

    return build_google_authorization_url(
        state=state,
        service=service,
    )


async def start_notion_connection(
    db,
    *,
    user_id: int,
):

    resource, metadata = await discover_notion_oauth()

    registration = await register_notion_client(
        metadata
    )

    verifier, challenge = generate_pkce()

    state = await create_oauth_state(
        db,
        user_id=user_id,
        provider="notion",
        pkce_verifier=verifier,
    )

    # Persist registration details and token endpoint
    # in OAuthState.oauth_metadata here.

    return build_notion_authorization_url(
        client_id=registration["client_id"],
        state=state,
        code_challenge=challenge,
        authorization_endpoint=metadata["authorization_endpoint"],
    )