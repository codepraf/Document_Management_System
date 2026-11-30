import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_rejects_non_postgres_url():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL="sqlite:///./local.db",
            JWT_SECRET_KEY="a" * 32,
        )


def test_settings_rejects_short_jwt_secret():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql+psycopg2://postgres:postgres@localhost:5432/doc_processor",
            JWT_SECRET_KEY="too-short",
        )


def test_settings_accepts_valid_configuration():
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg2://postgres:postgres@localhost:5432/doc_processor",
        JWT_SECRET_KEY="a" * 32,
    )
    assert cfg.max_upload_size_bytes == 10 * 1024 * 1024
    assert cfg.API_V1_PREFIX == "/api/v1"
