import os
from pathlib import Path

import pytest

# Provide deterministic fallback env vars only when a local .env file is absent
if not Path(".env").exists():
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+psycopg2://postgres:postgres@localhost:5432/doc_processor",
    )
    os.environ.setdefault(
        "JWT_SECRET_KEY",
        "test-secret-key-must-be-at-least-32-chars-long",
    )

from app.core.rate_limit import rate_limiter


@pytest.fixture(autouse=True)
def _reset_rate_limiter_between_tests():
    """Ensure per-IP rate-limit buckets are clean before every test."""
    rate_limiter.reset()
    yield
    rate_limiter.reset()
