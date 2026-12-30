import json

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse

from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.core.database import get_db

from telegram_bot.integrations.oauth.state import (
    create_oauth_state,
    consume_oauth_state,
)

from telegram_bot.integrations.oauth.google import (
    build_google_authorization_url,
    exchange_google_code,
    get_google_account,
)

from telegram_bot.integrations.oauth.notion import (
    discover_notion_oauth,
    register_notion_client,
    generate_pkce,
    build_notion_authorization_url,
    exchange_notion_code,
)

from telegram_bot.integrations.oauth.service import (
    save_oauth_connection,
)

from telegram_bot.core.security import (
    decrypt_secret,
)


router = APIRouter(
    prefix="/integrations/oauth",
    tags=["Integrations OAuth"],
)


@router.get("/google/start")
async def google_start(
    user_id: int,
    service: str,
    db: AsyncSession = Depends(get_db),
):

    state = await create_oauth_state(
        db,
        user_id=user_id,
        provider="google",
    )

    url = build_google_authorization_url(
        state=state,
        service=service,
    )

    return {"authorization_url": url}


@router.get("/google/callback")
async def google_callback(
    code: str,
    state: str,
    db: AsyncSession = Depends(get_db),
):

    try:

        oauth_state = await consume_oauth_state(
            db,
            raw_state=state,
            expected_provider="google",
        )

        token_data = await exchange_google_code(
            code
        )

        account = await get_google_account(
            token_data["access_token"]
        )

        connection = await save_oauth_connection(
            db,
            user_id=oauth_state.user_id,
            provider="google",
            token_data=token_data,
            account_email=account.get("email"),
        )

        return HTMLResponse(
            "<h2>Google account connected successfully.</h2>"
            "<p>You can return to Telegram.</p>"
        )

    except Exception as exc:

        raise HTTPException(
            status_code=400,
            detail="Google authorization failed.",
        ) from exc


@router.get("/notion/start")
async def notion_start(
    user_id: int,
    db: AsyncSession = Depends(get_db),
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

    # Store Notion registration details.
    from sqlalchemy import select
    from telegram_bot.models.oauth_state import OAuthState
    from telegram_bot.integrations.oauth.state import hash_state

    result = await db.execute(
        select(OAuthState).where(
            OAuthState.state_hash == hash_state(state)
        )
    )

    record = result.scalar_one()

    record.metadata = {
        "client_id": registration["client_id"],
        "token_endpoint": metadata["token_endpoint"],
        "authorization_endpoint": metadata["authorization_endpoint"],
    }

    await db.commit()

    url = build_notion_authorization_url(
        client_id=registration["client_id"],
        state=state,
        code_challenge=challenge,
        authorization_endpoint=metadata["authorization_endpoint"],
    )

    return {"authorization_url": url}


@router.get("/notion/callback")
async def notion_callback(
    code: str,
    state: str,
    db: AsyncSession = Depends(get_db),
):

    try:

        oauth_state = await consume_oauth_state(
            db,
            raw_state=state,
            expected_provider="notion",
        )

        verifier = decrypt_secret(
            oauth_state.encrypted_pkce_verifier
        )

        metadata = oauth_state.metadata

        token_data = await exchange_notion_code(
            code=code,
            code_verifier=verifier,
            client_id=metadata["client_id"],
            token_endpoint=metadata["token_endpoint"],
        )

        connection = await save_oauth_connection(
            db,
            user_id=oauth_state.user_id,
            provider="notion",
            token_data=token_data,
            workspace_name=token_data.get("workspace_name"),
        )

        return HTMLResponse(
            "<h2>Notion connected successfully.</h2>"
            "<p>You can return to Telegram.</p>"
        )

    except Exception as exc:

        raise HTTPException(
            status_code=400,
            detail="Notion authorization failed.",
        ) from exc