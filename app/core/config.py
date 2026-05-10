from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file.

    Phase 1 fields only (D-12). JWT_SECRET_KEY, ALGORITHM, and TOTP fields
    will be added in Phase 2.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # Database (D-01: sync SQLAlchemy, SQLite)
    DATABASE_URL: str

    # Cache (Redis sync client)
    REDIS_URL: str


# Module-level singleton (D-10). Import as:
#   from app.core.config import settings
settings = Settings()
