from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Always resolve .env relative to this package so startup works regardless of
# the working directory (repo root vs src/telegram_bot).
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    telegram_bot_token: str
    openai_api_key: str

    database_url: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/telegram_bot"
    )
    # None = auto-detect (SSL required for remote hosts such as Neon, disabled
    # for localhost Docker Postgres). Set True/False to override explicitly.
    database_ssl: bool | None = None

    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    app_env: str = "development"

    webhook_base_url: str = ""
    webhook_path: str = "/telegram/webhook"
    # Optional shared secret sent by Telegram in X-Telegram-Bot-Api-Secret-Token.
    telegram_webhook_secret: str | None = None

    port: int = 8000

    model_name: str = "gpt-4o-mini"
    model_temperature: float = 0.2
    model_max_tokens: int = 1000
    model_timeout: int = 30

    admin_username: str = "admin"
    admin_password: str = "admin"

    pinecone_api_key: str = ""
    pinecone_index_name: str = "telegram-ai-agent"

    embedding_model: str = "text-embedding-3-small"
    oauth_encryption_key: str = ""

    BACKEND_BASE_URL:str ="http://localhost:8000"

    NOTION_MCP_URL:str ="https://mcp.notion.com/mcp"
    GMAIL_MCP_URL:str ="https://gmailmcp.googleapis.com/mcp/v1self"
    CALENDAR_MCP_URL:str ="https://calendarmcp.googleapis.com/mcp/v1self"

    # S3 configuration. Bucket name is non-secret; credentials come from
    # AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY or the default AWS chain
    # (~/.aws/credentials, IAM role, etc.).
    aws_region: str = "ap-south-1"
    s3_document_bucket: str = "telegram-ai-documents"
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None

    redis_url: str = "redis://localhost:6379/0"

    # smtp_host: str = "smtp.gmail.com"
    # smtp_port: int = 587
    # smtp_username: str | None = None
    # smtp_password: str | None = None
    # smtp_from: str | None = None

    llm_model_input_cost: Decimal = Decimal("0.15")
    llm_model_output_cost: Decimal = Decimal("0.60")

    # Tavily web search configuration
    tavily_api_key: str | None = None
    tavily_max_results: int = 8
    tavily_research_model: str = "pro"

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
