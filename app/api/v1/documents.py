import uuid
from datetime import datetime
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Query,
    Request,
    UploadFile,
    status,
)
from pydantic import ValidationError

from app.api.deps import CurrentUser, DBSession, require_roles
from app.core.exceptions import ValidationDomainError
from app.models.document import Document, DocumentStatus
from app.models.user import User, UserRole
from app.schemas.common import MessageResponse, PaginatedResponse, error_responses
from app.schemas.document import (
    DocumentCreateResponse,
    DocumentDetailResponse,
    DocumentFilterParams,
    DocumentSortBy,
    DocumentStatusResponse,
    DocumentSummaryResponse,
    DocumentUpdateRequest,
    SortOrder,
)
from app.services.document_service import DocumentService
from app.tasks.document_tasks import process_document_task

router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
    responses=error_responses(400, 401, 403, 404, 409, 415, 422),
)

WriteUser = Annotated[User, Depends(require_roles(UserRole.USER, UserRole.ADMIN))]


@router.post(
    "",
    response_model=DocumentCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a PDF document for asynchronous text extraction",
)
def upload_document(
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: WriteUser,
    db: DBSession,
    file: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=255),
    description: str | None = Form(default=None, max_length=1000),
) -> Document:
    """Validate and save PDF upload, persist 'pending' row, and queue background extraction."""
    document = DocumentService.create_pending_document(
        db,
        current_user=current_user,
        file=file,
        title=title,
        description=description,
    )
    request_id = getattr(request.state, "request_id", None)
    background_tasks.add_task(process_document_task, document.id, request_id)
    return document


@router.get(
    "",
    response_model=PaginatedResponse[DocumentSummaryResponse],
    status_code=status.HTTP_200_OK,
    summary="List, filter, and search accessible documents",
)
def list_documents(
    current_user: CurrentUser,
    db: DBSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    doc_status: DocumentStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, min_length=1, max_length=200),
    created_after: datetime | None = Query(default=None),
    created_before: datetime | None = Query(default=None),
    sort_by: DocumentSortBy = Query(default=DocumentSortBy.CREATED_AT),
    sort_order: SortOrder = Query(default=SortOrder.DESC),
) -> PaginatedResponse[DocumentSummaryResponse]:
    """List documents with pagination, status/date filters, sorting, and full-text search."""
    try:
        filters = DocumentFilterParams(
            status=doc_status,
            search=search,
            created_after=created_after,
            created_before=created_before,
            sort_by=sort_by,
            sort_order=sort_order,
        )
    except ValidationError as exc:
        raise ValidationDomainError(
            "Invalid document filter parameters",
            details=[{"message": err.get("msg", "Invalid value")} for err in exc.errors()],
        ) from exc

    return DocumentService.list_documents(
        db,
        current_user=current_user,
        page=page,
        page_size=page_size,
        filters=filters,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get document details and extracted text",
)
def get_document(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> Document:
    """Retrieve document metadata, extracted text, and per-page content."""
    return DocumentService.get_document(
        db,
        document_id=document_id,
        current_user=current_user,
    )


@router.get(
    "/{document_id}/status",
    response_model=DocumentStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Poll document processing status",
)
def get_document_status(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> Document:
    """Return current processing status, page count, and any extraction error message."""
    return DocumentService.get_document_status(
        db,
        document_id=document_id,
        current_user=current_user,
    )


@router.post(
    "/{document_id}/reprocess",
    response_model=DocumentStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Re-queue a failed document for background extraction",
)
def reprocess_document(
    document_id: uuid.UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: WriteUser,
    db: DBSession,
) -> Document:
    """Reset a failed document to 'pending' and schedule a new background extraction job."""
    document = DocumentService.prepare_reprocess(
        db,
        document_id=document_id,
        current_user=current_user,
    )
    request_id = getattr(request.state, "request_id", None)
    background_tasks.add_task(process_document_task, document.id, request_id)
    return document


@router.patch(
    "/{document_id}",
    response_model=DocumentSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Update document metadata",
)
def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdateRequest,
    current_user: WriteUser,
    db: DBSession,
) -> Document:
    """Update editable document metadata (title/description)."""
    return DocumentService.update_document(
        db,
        document_id=document_id,
        payload=payload,
        current_user=current_user,
    )


@router.delete(
    "/{document_id}",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete a document and its stored PDF file",
)
def delete_document(
    document_id: uuid.UUID,
    current_user: WriteUser,
    db: DBSession,
) -> MessageResponse:
    """Delete a document record from PostgreSQL and remove its physical file."""
    DocumentService.delete_document(
        db,
        document_id=document_id,
        current_user=current_user,
    )
    return MessageResponse(message="Document deleted successfully")
