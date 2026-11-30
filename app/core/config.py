from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application configuration loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "Document Management & Processing System"
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    DEBUG: bool = False
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    API_V1_PREFIX: str = "/api/v1"

    # PostgreSQL Database
    DATABASE_URL: str
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DB_POOL_PRE_PING: bool = True
    DB_ECHO: bool = False

    # JWT Security
    JWT_SECRET_KEY: str = Field(min_length=32)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, ge=1)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, ge=1)

    # File Uploads & Storage
    MAX_UPLOAD_SIZE_MB: int = Field(default=10, ge=1, le=100)
    UPLOAD_DIR: Path = Path("storage/uploads")

    # CORS & Rate Limiting
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:8000"]
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_LOGIN_PER_MINUTE: int = Field(default=20, ge=1)
    RATE_LIMIT_EXTERNAL_PER_MINUTE: int = Field(default=60, ge=1)

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        """Ensure the configured connection string targets PostgreSQL."""
        if not value.startswith(("postgresql://", "postgresql+psycopg2://", "postgresql+psycopg://")):
            raise ValueError("DATABASE_URL must be a valid PostgreSQL connection string")
        return value

    @model_validator(mode="after")
    def validate_production_cors(self) -> "Settings":
        """Disallow wildcard CORS origins in production environments."""
        if self.APP_ENV == "production" and "*" in self.CORS_ORIGINS:
            raise ValueError("Wildcard CORS origin '*' is not allowed in production")
        return self

    @property
    def max_upload_size_bytes(self) -> int:
        """Return maximum allowed upload file size in bytes."""
        return self.MAX_UPLOAD_SIZE_MB * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()
