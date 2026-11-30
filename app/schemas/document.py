import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.document import DocumentStatus


class DocumentSortBy(StrEnum):
    """Allowed sort fields for document list queries."""

    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"
    ORIGINAL_FILENAME = "original_filename"
    FILE_SIZE_BYTES = "file_size_bytes"
    STATUS = "status"


class SortOrder(StrEnum):
    """Sort direction options."""

    ASC = "asc"
    DESC = "desc"


class DocumentFilterParams(BaseModel):
    """Validated filtering and sorting criteria for document listing."""

    status: DocumentStatus | None = None
    search: str | None = Field(default=None, min_length=1, max_length=200)
    created_after: datetime | None = None
    created_before: datetime | None = None
    sort_by: DocumentSortBy = DocumentSortBy.CREATED_AT
    sort_order: SortOrder = SortOrder.DESC

    @model_validator(mode="after")
    def validate_date_range(self) -> "DocumentFilterParams":
        """Ensure created_after does not exceed created_before when both are supplied."""
        if (
            self.created_after is not None
            and self.created_before is not None
            and self.created_after > self.created_before
        ):
            raise ValueError("created_after must be earlier than or equal to created_before")
        return self


class DocumentCreateResponse(BaseModel):
    """Response returned immediately when a PDF upload is accepted for processing."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str
    status: DocumentStatus
    file_size_bytes: int
    created_at: datetime


class DocumentUpdateRequest(BaseModel):
    """Editable metadata fields for an existing document."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=1000)


class DocumentSummaryResponse(BaseModel):
    """Lightweight document summary for list views (excludes extracted_text and stored_path)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    title: str | None
    description: str | None
    original_filename: str
    content_type: str
    file_size_bytes: int
    status: DocumentStatus
    page_count: int | None
    created_at: datetime
    updated_at: datetime


class DocumentPageResponse(BaseModel):
    """Extracted text for a single PDF page."""

    model_config = ConfigDict(from_attributes=True)

    page_number: int
    content: str


class DocumentDetailResponse(DocumentSummaryResponse):
    """Detailed document view including extracted text and per-page content (excludes stored_path)."""

    extracted_text: str | None
    error_message: str | None
    pages: list[DocumentPageResponse] = Field(default_factory=list)


class DocumentStatusResponse(BaseModel):
    """Lightweight status payload for polling asynchronous extraction progress."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: DocumentStatus
    page_count: int | None
    error_message: str | None
    updated_at: datetime
