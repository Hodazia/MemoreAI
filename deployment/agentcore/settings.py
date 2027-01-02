from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Local convenience only: on AgentCore this file does not exist and container env
# vars (injected by create_agent_runtime) are used instead. Real env vars always
# override values loaded from the file. Never copy .env into the Docker image.
_LOCAL_ENV = Path(__file__).resolve().parents[2] / "src" / "telegram_bot" / ".env"


class AgentCoreSettings(BaseSettings):
    # FastAPI backend (source of truth for user data, RAG, OAuth and approvals).
    # Must be reachable from where this agent runs (http://127.0.0.1:8000 locally,
    # https://api.<domain> when deployed on AgentCore).
    backend_base_url: str = "http://localhost:8000"
    backend_timeout_seconds: float = 30.0

    # Internal agent JWT (shared ONLY with FastAPI; distinct from user JWT auth).
    agent_internal_jwt_secret: str = ""
    agent_internal_jwt_issuer: str = "telegram-api"
    agent_internal_jwt_audience: str = "telegram-agent-api"

    # LLM
    openai_api_key: str = ""
    model_name: str = "gpt-4o-mini"
    model_temperature: float = 0.2
    model_max_tokens: int = 1000
    model_timeout: int = 30

    # Tavily web tools (optional: web tools are omitted when key is empty)
    tavily_api_key: str | None = None
    tavily_max_results: int = 8
    tavily_research_model: str = "pro"

    # HTTP server port inside container must be 8080 for AgentCore.
    # Use AGENTCORE_PORT for local runs (avoids clashing with backend PORT=8000).
    agentcore_port: int = 8080

    model_config = SettingsConfigDict(
        env_file=str(_LOCAL_ENV) if _LOCAL_ENV.exists() else None,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("backend_base_url", mode="before")
    @classmethod
    def _strip_trailing_slash(cls, value):
        return value.strip().rstrip("/") if isinstance(value, str) else value


@lru_cache
def get_settings() -> AgentCoreSettings:
    return AgentCoreSettings()
