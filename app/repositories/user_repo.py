import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.user import User, UserRole


class UserRepository:
    """Database persistence operations for User accounts."""

    @staticmethod
    def get_by_id(db: Session, user_id: uuid.UUID) -> User | None:
        return db.get(User, user_id)

    @staticmethod
    def get_by_email(db: Session, email: str) -> User | None:
        normalized = email.strip().lower()
        stmt = select(User).where(User.email == normalized)
        return db.scalar(stmt)

    @staticmethod
    def create(
        db: Session,
        *,
        email: str,
        hashed_password: str,
        full_name: str | None = None,
        role: UserRole = UserRole.USER,
    ) -> User:
        user = User(
            email=email.strip().lower(),
            hashed_password=hashed_password,
            full_name=full_name,
            role=role,
        )
        db.add(user)
        db.flush()
        db.refresh(user)
        return user

    @staticmethod
    def list_paginated(
        db: Session,
        *,
        page: int,
        page_size: int,
    ) -> tuple[list[User], int]:
        total = db.scalar(select(func.count()).select_from(User)) or 0
        offset = (page - 1) * page_size
        stmt = (
            select(User)
            .order_by(User.created_at.desc())
            .offset(offset)
            .limit(page_size)
        )
        users = list(db.scalars(stmt).all())
        return users, int(total)

    @staticmethod
    def update_role(db: Session, user: User, role: UserRole) -> User:
        user.role = role
        db.flush()
        db.refresh(user)
        return user
