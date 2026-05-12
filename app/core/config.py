from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file.

    Phase 1 fields (DATABASE_URL, REDIS_URL) plus Phase 2 JWT fields
    (JWT_SECRET_KEY, JWT_ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES, REFRESH_TOKEN_EXPIRE_DAYS)
    plus Phase 3 rate limiting fields (RATE_LIMIT_MAX_ATTEMPTS, RATE_LIMIT_WINDOW_SECONDS).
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

    # JWT configuration (D-07, Phase 2)
    JWT_SECRET_KEY: str  # Required; no default; must be set in .env
    JWT_ALGORITHM: str = "HS256"  # D-06: HS256 only — never derive from token header
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15  # D-05: 15 min access token TTL
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7  # D-07: 7 day refresh token TTL

    # Rate limiting (D-12, Phase 3)
    RATE_LIMIT_MAX_ATTEMPTS: int = 5      # Max failed attempts per window (RATE-04)
    RATE_LIMIT_WINDOW_SECONDS: int = 60  # Sliding window duration in seconds (RATE-04)


# Module-level singleton (D-10). Import as:
#   from app.core.config import settings
settings = Settings()
