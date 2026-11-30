import math
import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError, ValidationDomainError
from app.models.user import User, UserRole
from app.repositories.user_repo import UserRepository
from app.schemas.common import PaginatedResponse
from app.schemas.user import UserResponse


class UserService:
    """Business logic for user profile inspection and admin role management."""

    @staticmethod
    def list_users(
        db: Session,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedResponse[UserResponse]:
        """Return a paginated list of user accounts."""
        users, total = UserRepository.list_paginated(db, page=page, page_size=page_size)
        total_pages = math.ceil(total / page_size) if total > 0 else 0
        return PaginatedResponse[UserResponse](
            items=[UserResponse.model_validate(user) for user in users],
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    @staticmethod
    def update_user_role(
        db: Session,
        *,
        target_user_id: uuid.UUID,
        new_role: UserRole,
        acting_admin: User,
    ) -> User:
        """Update a user's RBAC role while preventing self-demotion by an admin."""
        target_user = UserRepository.get_by_id(db, target_user_id)
        if target_user is None:
            raise NotFoundError("User not found")

        if target_user.id == acting_admin.id and new_role != UserRole.ADMIN:
            raise ValidationDomainError("Admins cannot demote their own account")

        return UserRepository.update_role(db, target_user, new_role)
