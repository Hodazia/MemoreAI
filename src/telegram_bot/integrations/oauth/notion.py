
import base64
import hashlib
import secrets
import httpx

from urllib.parse import urlencode

from telegram_bot.core.config import get_settings


settings = get_settings()

NOTION_MCP_URL = "https://mcp.notion.com/mcp"


def b64url(data: bytes) -> str:

    return base64.urlsafe_b64encode(
        data
    ).decode().rstrip("=")


def generate_pkce():

    verifier = b64url(
        secrets.token_bytes(32)
    )

    challenge = b64url(
        hashlib.sha256(
            verifier.encode()
        ).digest()
    )

    return verifier, challenge


async def discover_notion_oauth():

    async with httpx.AsyncClient(timeout=30) as client:

        # Discover protected resource metadata.
        response = await client.get(
            "https://mcp.notion.com/.well-known/oauth-protected-resource"
        )

        response.raise_for_status()

        resource_metadata = response.json()

        auth_server = resource_metadata[
            "authorization_servers"
        ][0]

        # Discover authorization server metadata.
        metadata_url = (
            auth_server.rstrip("/")
            + "/.well-known/oauth-authorization-server"
        )

        response = await client.get(metadata_url)

        response.raise_for_status()

        auth_metadata = response.json()

        return resource_metadata, auth_metadata


async def register_notion_client(
    auth_metadata: dict,
):

    registration_endpoint = auth_metadata.get(
        "registration_endpoint"
    )

    if not registration_endpoint:
        raise RuntimeError(
            "Notion does not expose dynamic client registration."
        )

    redirect_uri = (
        f"{settings.backend_base_url}"
        "/integrations/oauth/notion/callback"
    )

    payload = {
        "client_name": "Telegram AI Assistant",
        "redirect_uris": [redirect_uri],
        "grant_types": [
            "authorization_code",
            "refresh_token",
        ],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }

    async with httpx.AsyncClient(timeout=30) as client:

        response = await client.post(
            registration_endpoint,
            json=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

        response.raise_for_status()

        return response.json()


def build_notion_authorization_url(
    *,
    client_id: str,
    state: str,
    code_challenge: str,
    authorization_endpoint: str,
):

    redirect_uri = (
        f"{settings.backend_base_url}"
        "/integrations/oauth/notion/callback"
    )

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "resource": NOTION_MCP_URL,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "consent",
    }

    return (
        authorization_endpoint
        + "?"
        + urlencode(params)
    )


async def exchange_notion_code(
    *,
    code: str,
    code_verifier: str,
    client_id: str,
    token_endpoint: str,
):

    redirect_uri = (
        f"{settings.backend_base_url}"
        "/integrations/oauth/notion/callback"
    )

    data = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
        "resource": NOTION_MCP_URL,
    }

    async with httpx.AsyncClient(timeout=30) as client:

        response = await client.post(
            token_endpoint,
            data=data,
        )

        response.raise_for_status()

        return response.json()


async def refresh_notion_token(
    *,
    refresh_token: str,
    client_id: str,
    token_endpoint: str,
):

    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
        "resource": NOTION_MCP_URL,
    }

    async with httpx.AsyncClient(timeout=30) as client:

        response = await client.post(
            token_endpoint,
            data=data,
        )

        response.raise_for_status()

        return response.json()
