from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt

from telegram_bot.core.config import get_settings

settings = get_settings()

# create a temporary token when Fastapi invokes agentcore, 
def create_agent_internal_token(
    *,
    user_id:int,
    conversation_id:int | None,
) -> str:
    if not settings.agent_internal_jwt_secret:
        raise RuntimeError(
            "Agent internal JWT secret is not configured"
        )

    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id),
        "conversation_id": conversation_id,

        "iss": settings.agent_internal_jwt_issuer,
        "aud": settings.agent_internal_jwt_audience,

        "iat": now,
        "exp": now + timedelta(minutes=5),

        "jti": str(uuid4()),

        "scope": [
            "agent:memory:read",
            "agent:memory:write",
            "agent:knowledge:search",
            "agent:approval:create",
            "agent:integration:read",
            "agent:mcp:read",
        ],
    }

    return jwt.encode(
        payload,
        settings.agent_internal_jwt_secret,
        algorithm="HS256",
    )