from typing import Any, Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class HealthResponse(BaseModel):
    """Response schema for the system health check endpoint."""

    status: str
    database: str
    app_name: str
    environment: str


class ErrorResponse(BaseModel):
    """Standardized API error payload returned by global exception handlers."""

    status_code: int
    error_code: str
    message: str
    request_id: str | None = None
    details: list[dict[str, Any]] | dict[str, Any] | None = None


class MessageResponse(BaseModel):
    """Generic confirmation response schema."""

    message: str


class PaginatedResponse(BaseModel, Generic[T]):
    """Generic pagination envelope for list endpoints."""

    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """Build OpenAPI response definitions referencing ErrorResponse for Swagger UI."""
    descriptions = {
        400: "Bad request or invalid file upload",
        401: "Missing, invalid, or expired authentication credentials",
        403: "Insufficient role, ownership, or API key scope permissions",
        404: "Requested resource was not found",
        409: "Resource uniqueness or state conflict",
        415: "Unsupported media type or non-PDF payload",
        422: "Request validation failed",
        429: "Rate limit exceeded",
        500: "Unexpected internal server error",
    }
    return {
        code: {"model": ErrorResponse, "description": descriptions.get(code, "Error response")}
        for code in status_codes
    }
