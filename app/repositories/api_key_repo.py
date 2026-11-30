import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.api_key import ApiKey


class ApiKeyRepository:
    """Database persistence operations for scoped external ApiKey records."""

    @staticmethod
    def create(
        db: Session,
        *,
        user_id: uuid.UUID,
        name: str,
        key_prefix: str,
        key_hash: str,
        scopes: list[str],
        expires_at: datetime | None = None,
    ) -> ApiKey:
        record = ApiKey(
            user_id=user_id,
            name=name,
            key_prefix=key_prefix,
            key_hash=key_hash,
            scopes=scopes,
            expires_at=expires_at,
        )
        db.add(record)
        db.flush()
        db.refresh(record)
        return record

    @staticmethod
    def get_by_id(db: Session, key_id: uuid.UUID) -> ApiKey | None:
        return db.get(ApiKey, key_id)

    @staticmethod
    def get_by_prefix(db: Session, key_prefix: str) -> list[ApiKey]:
        stmt = (
            select(ApiKey)
            .options(joinedload(ApiKey.user))
            .where(ApiKey.key_prefix == key_prefix)
        )
        return list(db.scalars(stmt).all())

    @staticmethod
    def list_for_user(db: Session, user_id: uuid.UUID) -> list[ApiKey]:
        stmt = (
            select(ApiKey)
            .where(ApiKey.user_id == user_id)
            .order_by(ApiKey.created_at.desc())
        )
        return list(db.scalars(stmt).all())

    @staticmethod
    def touch_last_used(db: Session, api_key: ApiKey, *, timestamp: datetime) -> None:
        api_key.last_used_at = timestamp
        db.flush()

    @staticmethod
    def revoke(db: Session, api_key: ApiKey) -> ApiKey:
        api_key.is_active = False
        db.flush()
        db.refresh(api_key)
        return api_key
