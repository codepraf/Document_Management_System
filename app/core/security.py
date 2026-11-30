import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jwt import PyJWTError

from app.core.config import settings
from app.core.exceptions import AuthenticationError

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    try:
        return _password_hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def hash_token(raw_token: str) -> str:
    """Return a deterministic SHA-256 hex digest for high-entropy tokens or API keys."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    """Compare a raw token against a stored SHA-256 hex digest in constant time."""
    return hmac.compare_digest(hash_token(raw_token), expected_hash)


def hash_api_key(raw_key: str) -> str:
    """Compute a server-keyed HMAC-SHA256 hex digest for an external API key."""
    return hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        raw_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_api_key_hash(raw_key: str, expected_hash: str) -> bool:
    """Verify a raw API key against its stored HMAC-SHA256 digest in constant time."""
    return hmac.compare_digest(hash_api_key(raw_key), expected_hash)


def _create_jwt_token(
    *,
    subject: str,
    role: str,
    token_type: Literal["access", "refresh"],
    expires_delta: timedelta,
) -> tuple[str, datetime]:
    """Build and sign a JWT with standard identity, role, type, and jti claims."""
    now = datetime.now(UTC)
    expires_at = now + expires_delta
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "type": token_type,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": str(uuid.uuid4()),
    }
    encoded = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return encoded, expires_at


def create_access_token(
    subject: str,
    role: str,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a short-lived access JWT and return (token, expires_in_seconds)."""
    delta = expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    token, _ = _create_jwt_token(
        subject=subject,
        role=role,
        token_type="access",
        expires_delta=delta,
    )
    return token, int(delta.total_seconds())


def create_refresh_token(
    subject: str,
    role: str,
    expires_delta: timedelta | None = None,
) -> tuple[str, datetime]:
    """Create a long-lived refresh JWT and return (token, expires_at_utc)."""
    delta = expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    return _create_jwt_token(
        subject=subject,
        role=role,
        token_type="refresh",
        expires_delta=delta,
    )


def decode_jwt_token(
    token: str,
    *,
    expected_type: Literal["access", "refresh"],
) -> dict[str, Any]:
    """Decode and validate a JWT signature, expiration, subject, and token type."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except PyJWTError as exc:
        raise AuthenticationError("Invalid or expired token") from exc

    if payload.get("type") != expected_type or not payload.get("sub"):
        raise AuthenticationError("Invalid token type or subject")

    return payload
