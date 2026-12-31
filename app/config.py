from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "skyknow-backend"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    API_V1_STR: str = "/api/v1"
    SECRET_KEY: SecretStr
    IDP_ENCRYPTION_KEY: SecretStr | None = None
    OIDC_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/oidc/callback"
    FRONTEND_URL: str = "http://localhost:7000"
    ALGORITHM: str = "HS256"

    # Database
    DATABASE_URL: str
    REDIS_URL: str
    SUPER_SUPER_ADMIN_EMAIL: str | None = None
    SUPER_SUPER_ADMIN_PASSWORD: SecretStr | None = None
    EMBEDDING_PROVIDER: str = "openai"
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    GEMINI_CHAT_MODEL: str = "gemini-3.5-flash-lite"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_EMBEDDING_MODEL: str = "nomic-embed-text"
    EMBEDDING_DIMS: int = 1536
    AI_DEFAULT_MODEL: str = "gpt-4o-mini"
    GEMINI_API_KEY: SecretStr | None = None
    OPENAI_API_KEY: SecretStr | None = None

    ACCESS_TOKEN_TTL_SECONDS: int = 15 * 60
    REFRESH_TOKEN_TTL_SECONDS: int = 30 * 24 * 60 * 60

    # Email & Invitations (reuses FRONTEND_URL above)
    EMAIL_PROVIDER: str = "console"  # "console" | "brevo" | "resend"
    EMAIL_API_KEY: SecretStr | None = None
    EMAIL_FROM: str = "noreply@localhost"
    EMAIL_FROM_NAME: str = "Knowledge Base"
    INVITE_TOKEN_TTL_HOURS: int = 48

    # Assets & Static File Storage (served by Nginx)
    ASSETS_STORAGE_DIR: str = "/var/www/skyknow/assets"
    ASSETS_PUBLIC_URL_PREFIX: str = "/assets"
    INGESTION_STAGING_DIR: str = "/var/www/skyknow/assets/ingestion_staging"

    # Use exact origins, including scheme and port. Set this in your environment.
    CORS_ALLOWED_ORIGINS: list[str] = []

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
