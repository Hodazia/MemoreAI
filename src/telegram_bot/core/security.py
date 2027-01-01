from datetime import datetime, timedelta, timezone
from functools import lru_cache

import jwt
from cryptography.fernet import Fernet
from pwdlib import PasswordHash

from telegram_bot.core.config import get_settings

password_hash = PasswordHash.recommended()


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet:
    """Return a Fernet instance for OAuth secret encryption.

    The key is loaded lazily so the app can boot (health checks, non-OAuth
    flows) even when OAuth is not configured. Operations that need encryption
    fail with a clear message if the key is missing/invalid.
    """
    settings = get_settings()
    key = (settings.oauth_encryption_key or "").strip()
    if not key:
        raise RuntimeError(
            "OAUTH_ENCRYPTION_KEY is not configured. Generate one with: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    try:
        return Fernet(key.encode())
    except Exception as exc:
        raise RuntimeError(
            "OAUTH_ENCRYPTION_KEY is invalid. It must be a 32-byte url-safe "
            "base64 Fernet key."
        ) from exc


def encrypt_secret(value: str) -> str:
    return _get_fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    return _get_fernet().decrypt(value.encode()).decode()

# hash the password
def hash_password(password: str) -> str:
    return password_hash.hash(password)

# verify the password,
def verify_password(
    password: str,
    hashed_password: str,
) -> bool:

    return password_hash.verify(
        password,
        hashed_password,
    )

# user_id -> jwt -> session_token!
def create_access_token(user_id: int) -> str:
    """Create a short-lived access JWT (exp is UTC-based)."""
    settings = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )
    payload = {"sub": str(user_id), "type": "access", "exp": expire}
    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def create_refresh_token(user_id: int) -> str:
    settings = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(
        days=settings.refresh_token_expire_days
    )
    payload = {"sub": str(user_id), "type": "refresh", "exp": expire}
    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def decode_token(token: str) -> dict:
    settings = get_settings()
    return jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )