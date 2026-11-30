from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DBSession
from app.core.rate_limit import rate_limit_dependency
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPairResponse,
)
from app.schemas.common import MessageResponse, error_responses
from app.schemas.user import UserResponse
from app.services.auth_service import AuthService

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
    responses=error_responses(401, 409, 422, 429),
)

_login_rate_limit = Depends(rate_limit_dependency("auth_login"))


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(payload: RegisterRequest, db: DBSession) -> User:
    """Create a new user account with the default 'user' role."""
    return AuthService.register(db, payload)


@router.post(
    "/login",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[_login_rate_limit],
    summary="Log in with email and password",
)
def login(payload: LoginRequest, db: DBSession) -> TokenPairResponse:
    """Authenticate user credentials and issue access + refresh tokens."""
    return AuthService.login(db, payload)


@router.post(
    "/token",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[_login_rate_limit],
    include_in_schema=False,
)
def oauth2_token(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: DBSession,
) -> TokenPairResponse:
    """OAuth2 password flow endpoint for Swagger UI interactive authorization."""
    return AuthService.authenticate_credentials(
        db,
        email=form_data.username,
        password=form_data.password,
    )


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate refresh token and issue a new token pair",
)
def refresh_tokens(payload: RefreshRequest, db: DBSession) -> TokenPairResponse:
    """Validate refresh token, revoke old token, and issue a fresh token pair."""
    return AuthService.refresh(db, payload.refresh_token)


@router.post(
    "/logout",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Log out and revoke refresh token",
)
def logout(
    payload: LogoutRequest,
    current_user: CurrentUser,
    db: DBSession,
) -> MessageResponse:
    """Revoke the user's active refresh token."""
    AuthService.logout(db, payload.refresh_token, current_user=current_user)
    return MessageResponse(message="Successfully logged out")
