import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import CurrentUser, DBSession, require_roles
from app.models.api_key import ApiKey
from app.models.user import User, UserRole
from app.schemas.api_key import ApiKeyCreatedResponse, ApiKeyCreateRequest, ApiKeyResponse
from app.schemas.common import MessageResponse, error_responses
from app.services.api_key_service import ApiKeyService

router = APIRouter(
    prefix="/api-keys",
    tags=["API Keys"],
    responses=error_responses(401, 403, 404, 422),
)

WriteUser = Annotated[User, Depends(require_roles(UserRole.USER, UserRole.ADMIN))]


@router.post(
    "",
    response_model=ApiKeyCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a new scoped API key",
)
def create_api_key(
    payload: ApiKeyCreateRequest,
    current_user: WriteUser,
    db: DBSession,
) -> ApiKeyCreatedResponse:
    """Create a scoped API key and return its plaintext secret once."""
    return ApiKeyService.create_api_key(
        db,
        current_user=current_user,
        payload=payload,
    )


@router.get(
    "",
    response_model=list[ApiKeyResponse],
    status_code=status.HTTP_200_OK,
    summary="List API keys owned by the current user",
)
def list_api_keys(
    current_user: CurrentUser,
    db: DBSession,
) -> list[ApiKey]:
    """List API key metadata (prefix, scopes, active status, last_used_at)."""
    return ApiKeyService.list_api_keys(db, current_user=current_user)


@router.delete(
    "/{key_id}",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke an API key",
)
def revoke_api_key(
    key_id: uuid.UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> MessageResponse:
    """Immediately deactivate an API key so future requests are rejected."""
    ApiKeyService.revoke_api_key(
        db,
        key_id=key_id,
        current_user=current_user,
    )
    return MessageResponse(message="API key revoked successfully")
