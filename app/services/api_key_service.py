import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError, NotFoundError, PermissionDeniedError
from app.core.security import hash_api_key, verify_api_key_hash
from app.models.api_key import ApiKey
from app.models.user import User, UserRole
from app.repositories.api_key_repo import ApiKeyRepository
from app.schemas.api_key import ApiKeyCreateRequest, ApiKeyCreatedResponse

_KEY_NAMESPACE = "dmp_live"


class ApiKeyService:
    """Business logic for scoped API key lifecycle and verification."""

    @staticmethod
    def _extract_prefix(raw_key: str) -> str | None:
        """Extract 'dmp_live_<prefix>' from 'dmp_live_<prefix>_<secret>'."""
        parts = raw_key.split("_", 3)
        if len(parts) != 4:
            return None
        if parts[0] != "dmp" or parts[1] != "live" or not parts[2] or not parts[3]:
            return None
        return f"{_KEY_NAMESPACE}_{parts[2]}"

    @classmethod
    def create_api_key(
        cls,
        db: Session,
        *,
        current_user: User,
        payload: ApiKeyCreateRequest,
    ) -> ApiKeyCreatedResponse:
        """Generate a prefixed API key, store only its HMAC hash, and return secret once."""
        if current_user.role not in (UserRole.USER, UserRole.ADMIN):
            raise PermissionDeniedError("Viewers are not permitted to create API keys")

        prefix_token = secrets.token_hex(4)
        secret_token = secrets.token_urlsafe(32)
        key_prefix = f"{_KEY_NAMESPACE}_{prefix_token}"
        raw_secret_key = f"{key_prefix}_{secret_token}"

        record = ApiKeyRepository.create(
            db,
            user_id=current_user.id,
            name=payload.name.strip(),
            key_prefix=key_prefix,
            key_hash=hash_api_key(raw_secret_key),
            scopes=[scope.value for scope in payload.scopes],
            expires_at=payload.expires_at,
        )

        return ApiKeyCreatedResponse(
            id=record.id,
            name=record.name,
            key_prefix=record.key_prefix,
            scopes=record.scopes,
            is_active=record.is_active,
            last_used_at=record.last_used_at,
            expires_at=record.expires_at,
            created_at=record.created_at,
            secret_key=raw_secret_key,
        )

    @staticmethod
    def list_api_keys(db: Session, *, current_user: User) -> list[ApiKey]:
        """Return API key metadata records belonging to the authenticated user."""
        return ApiKeyRepository.list_for_user(db, current_user.id)

    @staticmethod
    def revoke_api_key(
        db: Session,
        *,
        key_id: uuid.UUID,
        current_user: User,
    ) -> ApiKey:
        """Revoke an API key immediately after enforcing ownership or admin role."""
        record = ApiKeyRepository.get_by_id(db, key_id)
        if record is None:
            raise NotFoundError("API key not found")

        if record.user_id != current_user.id and current_user.role != UserRole.ADMIN:
            raise PermissionDeniedError("You do not have permission to revoke this API key")

        return ApiKeyRepository.revoke(db, record)

    @classmethod
    def authenticate_api_key(
        cls,
        db: Session,
        *,
        raw_key: str,
        required_scopes: tuple[str, ...],
    ) -> tuple[ApiKey, User]:
        """Verify X-API-Key prefix, constant-time hash, status, expiry, and scopes."""
        key_prefix = cls._extract_prefix(raw_key)
        if key_prefix is None:
            raise AuthenticationError("Invalid API key")

        candidates = ApiKeyRepository.get_by_prefix(db, key_prefix)
        matched: ApiKey | None = None
        for candidate in candidates:
            if verify_api_key_hash(raw_key, candidate.key_hash):
                matched = candidate
                break

        if matched is None:
            raise AuthenticationError("Invalid API key")

        if not matched.is_active:
            raise AuthenticationError("API key has been revoked")

        now = datetime.now(UTC)
        if matched.expires_at is not None and matched.expires_at <= now:
            raise AuthenticationError("API key has expired")

        if matched.user is None or not matched.user.is_active:
            raise AuthenticationError("Owning user account is inactive")

        if required_scopes and not set(required_scopes).issubset(set(matched.scopes)):
            raise PermissionDeniedError("API key lacks required scope for this operation")

        ApiKeyRepository.touch_last_used(db, matched, timestamp=now)
        db.commit()
        return matched, matched.user
