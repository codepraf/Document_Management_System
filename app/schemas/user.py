import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr

from app.models.user import UserRole


class UserResponse(BaseModel):
    """Public representation of a user account (excludes hashed_password)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str | None
    role: UserRole
    is_active: bool
    created_at: datetime
    updated_at: datetime


class UserUpdateRoleRequest(BaseModel):
    """Admin payload for changing a user's RBAC role."""

    model_config = ConfigDict(extra="forbid")

    role: UserRole
