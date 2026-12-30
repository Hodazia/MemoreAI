
import httpx

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from telegram_bot.core.config import get_settings


settings = get_settings()

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

GOOGLE_SCOPES = {
    "gmail": [
        "openid",
        "email",
        "https://www.googleapis.com/auth/gmail.readonly",
    ],
    "calendar": [
        "openid",
        "email",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        "https://www.googleapis.com/auth/calendar.events.readonly",
        "https://www.googleapis.com/auth/calendar.events.freebusy",
    ],
}


def build_google_authorization_url(
    *,
    state: str,
    service: str,
):

    if service not in GOOGLE_SCOPES:
        raise ValueError("Unsupported Google service.")

    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": (
            f"{settings.backend_base_url}"
            "/integrations/oauth/google/callback"
        ),
        "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES[service]),
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": state,
    }

    return (
        f"{GOOGLE_AUTH_URL}?"
        f"{urlencode(params)}"
    )


async def exchange_google_code(
    code: str,
):

    data = {
        "code": code,
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        "redirect_uri": (
            f"{settings.backend_base_url}"
            "/integrations/oauth/google/callback"
        ),
        "grant_type": "authorization_code",
    }

    async with httpx.AsyncClient(timeout=30) as client:

        response = await client.post(
            GOOGLE_TOKEN_URL,
            data=data,
        )

        response.raise_for_status()

        return response.json()


async def refresh_google_token(
    refresh_token: str,
):

    data = {
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }

    async with httpx.AsyncClient(timeout=30) as client:

        response = await client.post(
            GOOGLE_TOKEN_URL,
            data=data,
        )

        response.raise_for_status()

        return response.json()


async def get_google_account(
    access_token: str,
):

    async with httpx.AsyncClient(timeout=30) as client:

        response = await client.get(
            GOOGLE_USERINFO_URL,
            headers={
                "Authorization": f"Bearer {access_token}"
            },
        )

        response.raise_for_status()

        return response.json()
