import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models.user import User, UserRole
from app.repositories.token_repo import TokenRepository
from app.repositories.user_repo import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenPairResponse


class AuthService:
    """Business logic for registration, login, JWT issuance, rotation, and logout."""

    @staticmethod
    def _issue_token_pair(db: Session, user: User) -> TokenPairResponse:
        subject = str(user.id)
        role = user.role.value
        access_token, expires_in = create_access_token(subject=subject, role=role)
        refresh_token, refresh_expires_at = create_refresh_token(subject=subject, role=role)

        TokenRepository.create(
            db,
            user_id=user.id,
            token_hash=hash_token(refresh_token),
            expires_at=refresh_expires_at,
        )
        return TokenPairResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=expires_in,
        )

    @classmethod
    def register(cls, db: Session, payload: RegisterRequest) -> User:
        """Register a new active user with the default 'user' role."""
        existing = UserRepository.get_by_email(db, payload.email)
        if existing is not None:
            raise ConflictError("An account with this email already exists")

        return UserRepository.create(
            db,
            email=payload.email,
            hashed_password=hash_password(payload.password),
            full_name=payload.full_name,
            role=UserRole.USER,
        )

    @classmethod
    def login(cls, db: Session, payload: LoginRequest) -> TokenPairResponse:
        """Verify user credentials and issue a new access/refresh token pair."""
        user = UserRepository.get_by_email(db, payload.email)
        if user is None or not verify_password(payload.password, user.hashed_password):
            raise AuthenticationError("Invalid email or password")

        if not user.is_active:
            raise AuthenticationError("User account is inactive")

        return cls._issue_token_pair(db, user)

    @classmethod
    def authenticate_credentials(
        cls, db: Session, *, email: str, password: str
    ) -> TokenPairResponse:
        """Authenticate via raw email/password strings (for OAuth2 form login)."""
        return cls.login(db, LoginRequest(email=email, password=password))

    @classmethod
    def refresh(cls, db: Session, refresh_token_raw: str) -> TokenPairResponse:
        """Validate a refresh token, detect replay reuse, rotate it, and issue a new pair."""
        payload = decode_jwt_token(refresh_token_raw, expected_type="refresh")
        try:
            user_id = uuid.UUID(str(payload["sub"]))
        except ValueError as exc:
            raise AuthenticationError("Invalid token subject") from exc

        stored = TokenRepository.get_by_hash(db, hash_token(refresh_token_raw))
        if stored is None or stored.user_id != user_id:
            raise AuthenticationError("Invalid refresh token")

        if stored.revoked_at is not None:
            # Replay/theft detected: revoke all active sessions for this user and persist
            TokenRepository.revoke_all_for_user(db, stored.user_id)
            db.commit()
            raise AuthenticationError("Refresh token has been revoked")

        if stored.expires_at <= datetime.now(UTC):
            raise AuthenticationError("Refresh token has expired")

        user = UserRepository.get_by_id(db, stored.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("User account is inactive or missing")

        TokenRepository.revoke(db, stored)
        return cls._issue_token_pair(db, user)

    @classmethod
    def logout(cls, db: Session, refresh_token_raw: str, *, current_user: User) -> None:
        """Revoke the supplied refresh token belonging to the authenticated user."""
        payload = decode_jwt_token(refresh_token_raw, expected_type="refresh")
        try:
            token_user_id = uuid.UUID(str(payload["sub"]))
        except ValueError as exc:
            raise AuthenticationError("Invalid token subject") from exc

        if token_user_id != current_user.id:
            raise AuthenticationError("Refresh token does not belong to the current user")

        stored = TokenRepository.get_by_hash(db, hash_token(refresh_token_raw))
        if stored is None or stored.user_id != current_user.id:
            raise AuthenticationError("Invalid refresh token")

        if stored.revoked_at is None:
            TokenRepository.revoke(db, stored)
