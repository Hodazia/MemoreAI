from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.api.dependencies import get_current_user
from telegram_bot.core.config import get_settings
from telegram_bot.core.database import get_db
from telegram_bot.models.user import User
from telegram_bot.services.integration_service import (
    SUPPORTED_INTEGRATIONS,
    list_user_connections,
    normalize_integration,
    start_google_connection,
    start_notion_connection,
)


router = APIRouter(
    prefix="/integrations",
    tags=["Integrations"],
)


def _serialize_connection(c) -> dict:
    return {
        "id": c.id,
        "provider": c.provider,
        "status": c.status,
        "account_email": c.account_email,
        "workspace_name": c.workspace_name,
        "scopes": c.scopes or [],
        "expires_at": c.expires_at,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


@router.get("")
async def list_integrations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List connected integrations for the current user."""
    connections = await list_user_connections(db, user_id=current_user.id)
    return {
        "supported": list(SUPPORTED_INTEGRATIONS),
        "connections": [_serialize_connection(c) for c in connections],
    }


@router.get("/{integration}/connect-url")
async def get_connect_url(
    integration: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return an OAuth authorization URL for the requested integration.

    The frontend can redirect the user to this URL; the existing OAuth callback
    endpoints complete the connection. No DB schema changes.
    """
    name = normalize_integration(integration)
    if name is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported integration. Supported: {', '.join(SUPPORTED_INTEGRATIONS)}",
        )

    settings = get_settings()
    if name in {"gmail", "calendar"} and (
        not settings.google_client_id or not settings.google_client_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured.",
        )

    try:
        if name in {"gmail", "calendar"}:
            url = await start_google_connection(
                db, user_id=current_user.id, service=name
            )
        else:
            url = await start_notion_connection(db, user_id=current_user.id)
    except ValueError as exc:
        # Misconfiguration (missing OAuth env vars etc.) surfaced as 503.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return {
        "integration": name,
        "authorization_url": url,
    }
