import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.refresh_token import RefreshToken


class TokenRepository:
    """Database persistence operations for hashed RefreshToken records."""

    @staticmethod
    def create(
        db: Session,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> RefreshToken:
        record = RefreshToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        db.add(record)
        db.flush()
        db.refresh(record)
        return record

    @staticmethod
    def get_by_hash(db: Session, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        return db.scalar(stmt)

    @staticmethod
    def revoke(
        db: Session,
        token: RefreshToken,
        *,
        revoked_at: datetime | None = None,
    ) -> RefreshToken:
        token.revoked_at = revoked_at or datetime.now(UTC)
        db.flush()
        return token

    @staticmethod
    def revoke_all_for_user(db: Session, user_id: uuid.UUID) -> int:
        now = datetime.now(UTC)
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        result = db.execute(stmt)
        return int(result.rowcount or 0)
