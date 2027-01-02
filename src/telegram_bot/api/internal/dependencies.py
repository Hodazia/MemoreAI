import jwt

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from telegram_bot.core.config import get_settings

settings = get_settings()

bearer_scheme = HTTPBearer(auto_error=True)

async def get_agent_identity(
    credentials: HTTPAuthorizationCredentials = Depends(
        bearer_scheme
    ),
):
    try:

        payload = jwt.decode(
            credentials.credentials,
            settings.agent_internal_jwt_secret,
            algorithms=["HS256"],
            issuer=settings.agent_internal_jwt_issuer,
            audience=settings.agent_internal_jwt_audience,
            options={
                "require": [
                    "exp",
                    "iat",
                    "sub",
                    "jti",
                ]
            },
        )

        return {
            "user_id": int(payload["sub"]),
            "conversation_id": payload.get("conversation_id"),
            "scopes": set(payload.get("scope", [])),
            "token_id": payload["jti"],
        }

    except (
        jwt.InvalidTokenError,
        ValueError,
        TypeError,
        KeyError,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid internal agent token",
        )


def require_agent_scope(required_scope: str):

    async def verify_scope(
        identity=Depends(get_agent_identity),
    ):

        if required_scope not in identity["scopes"]:
            raise HTTPException(
                status_code=403,
                detail="Insufficient permissions",
            )

        return identity

    return verify_scope