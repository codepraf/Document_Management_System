import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AuthenticationError, PermissionDeniedError
from app.core.security import decode_jwt_token
from app.db.session import get_db
from app.models.api_key import ApiKey
from app.models.user import User, UserRole
from app.repositories.user_repo import UserRepository
from app.services.api_key_service import ApiKeyService

DBSession = Annotated[Session, Depends(get_db)]

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_PREFIX}/auth/token",
    auto_error=False,
)

api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
)


@dataclass(frozen=True)
class ApiKeyContext:
    """Authenticated external API key and its owning user account."""

    api_key: ApiKey
    user: User


def get_current_user(
    db: DBSession,
    token: Annotated[str | None, Depends(oauth2_scheme)],
) -> User:
    """Authenticate Bearer access JWT and verify the target user exists and is active."""
    if not token:
        raise AuthenticationError("Missing authentication token")

    payload = decode_jwt_token(token, expected_type="access")
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise AuthenticationError("Invalid token subject") from exc

    user = UserRepository.get_by_id(db, user_id)
    if user is None:
        raise AuthenticationError("User not found")
    if not user.is_active:
        raise AuthenticationError("User account is inactive")

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed_roles: UserRole) -> Callable[[CurrentUser], User]:
    """Dependency factory enforcing that the authenticated user holds an allowed role."""

    def _role_checker(current_user: CurrentUser) -> User:
        if current_user.role not in allowed_roles:
            raise PermissionDeniedError(
                "You do not have permission to perform this operation"
            )
        return current_user

    return _role_checker


AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]


def verify_api_key(
    *required_scopes: str,
) -> Callable[[DBSession, str | None], ApiKeyContext]:
    """Dependency factory authenticating X-API-Key headers and enforcing required scopes."""

    def _api_key_checker(
        db: DBSession,
        raw_key: Annotated[str | None, Depends(api_key_header)],
    ) -> ApiKeyContext:
        if not raw_key:
            raise AuthenticationError("Missing X-API-Key header")

        api_key, user = ApiKeyService.authenticate_api_key(
            db,
            raw_key=raw_key,
            required_scopes=required_scopes,
        )
        return ApiKeyContext(api_key=api_key, user=user)

    return _api_key_checker
