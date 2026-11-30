import uuid
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApiKeyScope(StrEnum):
    """Supported permission scopes for external API keys."""

    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_INGEST = "documents:ingest"


class ApiKeyCreateRequest(BaseModel):
    """Payload for generating a new scoped API key."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    scopes: list[ApiKeyScope] = Field(min_length=1)
    expires_at: datetime | None = None

    @field_validator("scopes")
    @classmethod
    def deduplicate_scopes(cls, value: list[ApiKeyScope]) -> list[ApiKeyScope]:
        """Deduplicate scopes while preserving declaration order."""
        return list(dict.fromkeys(value))

    @field_validator("expires_at")
    @classmethod
    def validate_future_expiry(cls, value: datetime | None) -> datetime | None:
        """Reject expiration timestamps that are already in the past."""
        if value is not None:
            normalized = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
            if normalized <= datetime.now(UTC):
                raise ValueError("expires_at must be in the future")
            return normalized
        return None


class ApiKeyResponse(BaseModel):
    """API key metadata representation (excludes secret_key and key_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    last_used_at: datetime | None
    expires_at: datetime | None
    created_at: datetime


class ApiKeyCreatedResponse(ApiKeyResponse):
    """Response returned once upon API key creation containing the plaintext secret."""

    secret_key: str
