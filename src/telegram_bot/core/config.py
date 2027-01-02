from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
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

    # S3 configuration. Bucket name is non-secret; credentials come from
    # AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY or the default AWS chain
    # (~/.aws/credentials, IAM role, etc.).
    aws_region: str = "ap-south-1"
    s3_document_bucket: str = "telegram-ai-documents"
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None

    # Public base URL of this backend, used to build OAuth callback URLs.
    # Example: https://your-domain.example.com (no trailing path required)
    backend_base_url: str = "http://localhost:8000"

    # Fernet key for encrypting OAuth credentials at rest.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    oauth_encryption_key: str = ""

    # Google OAuth (Gmail/Calendar)
    google_client_id: str | None = None
    google_client_secret: str | None = None

    # MCP server endpoints (user-authenticated OAuth MCP connectors).
    # /mcp/v1self is used for Google Workspace MCP because this agent does not
    # support MCP form elicitation (https://gmail.mcp.claude.com is unreachable).
    gmail_mcp_url: str = "https://gmailmcp.googleapis.com/mcp/v1"
    calendar_mcp_url: str = "https://calendarmcp.googleapis.com/mcp/v1"
    notion_mcp_url: str = "https://mcp.notion.com/mcp"

    redis_url: str = "redis://localhost:6379/0" # we have not used redis so we can remove it 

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


    # AgentCore - optional; when agentcore_runtime_arn or agentcore_local_url is
    # non-empty, chat handlers invoke the remote agent instead of in-process ask_agent.
    agentcore_runtime_arn: str = ""
    agentcore_local_url: str = ""
    agentcore_region: str = ""
    agentcore_invoke_timeout: int = 240
    agentcore_enabled: bool = False

    # Internal API authentication
    agent_internal_jwt_secret: str = ""
    agent_internal_jwt_issuer: str = "telegram-api"
    agent_internal_jwt_audience: str = "telegram-agent-api"

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("backend_base_url", "webhook_base_url", mode="before")
    @classmethod
    def _strip_trailing_slash(cls, value):
        if isinstance(value, str):
            return value.strip().rstrip("/")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
