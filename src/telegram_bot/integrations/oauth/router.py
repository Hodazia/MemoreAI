import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.core.config import get_settings
from telegram_bot.core.database import get_db
from telegram_bot.core.security import decrypt_secret
from telegram_bot.integrations.oauth.google import (
    GOOGLE_SCOPES,
    build_google_authorization_url,
    exchange_google_code,
    get_google_account,
)
from telegram_bot.integrations.oauth.notion import (
    build_notion_authorization_url,
    discover_notion_oauth,
    exchange_notion_code,
    generate_pkce,
    register_notion_client,
)
from telegram_bot.integrations.oauth.service import save_oauth_connection
from telegram_bot.integrations.oauth.state import (
    consume_oauth_state,
    create_oauth_state,
    hash_state,
)
from telegram_bot.models.oauth_state import OAuthState

logger = logging.getLogger(__name__)
settings = get_settings()


router = APIRouter(
    prefix="/integrations/oauth",
    tags=["Integrations OAuth"],
)


@router.get("/google/start")
async def google_start(
    user_id: int = Query(..., ge=1),
    service: str = Query("gmail"),
    db: AsyncSession = Depends(get_db),
):
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(
            status_code=503,
            detail="Google OAuth is not configured (missing GOOGLE_CLIENT_ID/SECRET).",
        )

    if service not in GOOGLE_SCOPES:
        raise HTTPException(status_code=400, detail="Unsupported Google service.")

    state = await create_oauth_state(
        db,
        user_id=user_id,
        provider="google",
        metadata={"service": service, "scopes": GOOGLE_SCOPES[service]},
    )
    url = build_google_authorization_url(state=state, service=service)
    return {"authorization_url": url}


@router.get("/google/callback")
async def google_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    if error or not code or not state:
        detail = error or "missing_code_or_state"
        return HTMLResponse(
            "<h2>Google authorization was not completed.</h2>"
            f"<p>Error: {detail}</p>"
            "<p>You can close this tab and retry /connect in Telegram.</p>",
            status_code=400,
        )
    try:
        oauth_state = await consume_oauth_state(
            db,
            raw_state=state,
            expected_provider="google",
        )
        token_data = await exchange_google_code(code)
        account = await get_google_account(token_data["access_token"])
        await save_oauth_connection(
            db,
            user_id=oauth_state.user_id,
            provider="google",
            token_data=token_data,
            account_email=account.get("email"),
            scopes=(oauth_state.state_metadata or {}).get("scopes"),
        )
        return HTMLResponse(
            "<h2>Google account connected successfully.</h2>"
            "<p>You can return to Telegram.</p>"
        )
    except Exception as exc:
        logger.exception("Google OAuth callback failed")
        raise HTTPException(
            status_code=400,
            detail="Google authorization failed.",
        ) from exc


@router.get("/notion/start")
async def notion_start(
    user_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_db),
):
    resource, metadata = await discover_notion_oauth()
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
            "resource": (resource or {}).get("resource"),
        },
    )

    # Persist registration details in the one-time state record.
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
        if not oauth_state.encrypted_pkce_verifier:
            raise ValueError("Missing PKCE verifier for Notion OAuth state.")
        verifier = decrypt_secret(oauth_state.encrypted_pkce_verifier)
        metadata = oauth_state.state_metadata or {}
        token_data = await exchange_notion_code(
            code=code,
            code_verifier=verifier,
            client_id=metadata["client_id"],
            token_endpoint=metadata["token_endpoint"],
        )
        await save_oauth_connection(
            db,
            user_id=oauth_state.user_id,
            provider="notion",
            token_data=token_data,
            workspace_name=token_data.get("workspace_name"),
            account_email=token_data.get("owner", {}).get("user", {}).get("person", {}).get("email")
            if isinstance(token_data.get("owner"), dict)
            else None,
            scopes=token_data.get("scope", "").split() if token_data.get("scope") else None,
            provider_metadata={
                "client_id": metadata.get("client_id"),
                "token_endpoint": metadata.get("token_endpoint"),
            },
        )
        return HTMLResponse(
            "<h2>Notion connected successfully.</h2>"
            "<p>You can return to Telegram.</p>"
        )
    except Exception as exc:
        logger.exception("Notion OAuth callback failed")
        raise HTTPException(
            status_code=400,
            detail="Notion authorization failed.",
        ) from exc