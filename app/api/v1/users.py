import uuid

from fastapi import APIRouter, Query, status

from app.api.deps import AdminUser, CurrentUser, DBSession
from app.models.user import User
from app.schemas.common import PaginatedResponse, error_responses
from app.schemas.user import UserResponse, UserUpdateRoleRequest
from app.services.user_service import UserService

router = APIRouter(
    prefix="/users",
    tags=["Users"],
    responses=error_responses(401, 403, 404, 422),
)


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get current user profile",
)
def get_my_profile(current_user: CurrentUser) -> User:
    """Return the authenticated user's own profile."""
    return current_user


@router.get(
    "",
    response_model=PaginatedResponse[UserResponse],
    status_code=status.HTTP_200_OK,
    summary="List all users (admin only)",
)
def list_users(
    _admin: AdminUser,
    db: DBSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedResponse[UserResponse]:
    """Return a paginated list of registered user accounts (admin only)."""
    return UserService.list_users(db, page=page, page_size=page_size)


@router.patch(
    "/{user_id}/role",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a user's RBAC role (admin only)",
)
def update_user_role(
    user_id: uuid.UUID,
    payload: UserUpdateRoleRequest,
    admin_user: AdminUser,
    db: DBSession,
) -> User:
    """Assign a new RBAC role to a target user (admin only)."""
    return UserService.update_user_role(
        db,
        target_user_id=user_id,
        new_role=payload.role,
        acting_admin=admin_user,
    )
