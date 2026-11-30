from datetime import timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import AuthenticationError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    hash_api_key,
    hash_password,
    hash_token,
    verify_api_key_hash,
    verify_password,
    verify_token_hash,
)


def test_argon2_password_hashing_and_verification():
    hashed = hash_password("MySecurePass!123")
    assert hashed.startswith("$argon2")
    assert verify_password("MySecurePass!123", hashed) is True
    assert verify_password("WrongPassword", hashed) is False
    assert verify_password("anything", "not-a-valid-argon2-hash") is False


def test_token_and_api_key_constant_time_hashing():
    raw_token = "sample-refresh-jwt-string"
    digest = hash_token(raw_token)
    assert digest != raw_token
    assert len(digest) == 64
    assert verify_token_hash(raw_token, digest) is True
    assert verify_token_hash("tampered", digest) is False

    raw_key = "dmp_live_1234abcd_supersecretvalue"
    key_digest = hash_api_key(raw_key)
    assert key_digest != raw_key
    assert verify_api_key_hash(raw_key, key_digest) is True
    assert verify_api_key_hash("dmp_live_1234abcd_wrong", key_digest) is False


def test_jwt_claims_expiration_and_type_checks():
    access_token, ttl = create_access_token(subject="user-123", role="user")
    assert ttl > 0
    claims = decode_jwt_token(access_token, expected_type="access")
    assert claims["sub"] == "user-123"
    assert claims["role"] == "user"
    assert claims["type"] == "access"

    # Refresh token cannot pass as access token
    refresh_token, _ = create_refresh_token(subject="user-123", role="user")
    with pytest.raises(AuthenticationError):
        decode_jwt_token(refresh_token, expected_type="access")

    # Expired token rejected
    expired_token, _ = create_access_token(
        subject="user-123",
        role="user",
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(AuthenticationError):
        decode_jwt_token(expired_token, expected_type="access")


def test_production_cors_rejects_wildcard():
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg2://postgres:postgres@localhost:5432/doc_processor",
            JWT_SECRET_KEY="a" * 32,
            CORS_ORIGINS=["*"],
        )
