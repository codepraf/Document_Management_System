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

from app.api.deps import ApiKeyContext, DBSession, verify_api_key
from app.core.rate_limit import rate_limit_dependency
from app.models.document import Document, DocumentStatus
from app.schemas.common import PaginatedResponse, error_responses
from app.schemas.document import (
    DocumentCreateResponse,
    DocumentFilterParams,
    DocumentSummaryResponse,
)
from app.services.document_service import DocumentService
from app.tasks.document_tasks import process_document_task

router = APIRouter(
    prefix="/external",
    tags=["External Integrations"],
    dependencies=[Depends(rate_limit_dependency("external_api"))],
    responses=error_responses(400, 401, 403, 415, 422, 429),
)

IngestKeyAuth = Annotated[ApiKeyContext, Depends(verify_api_key("documents:ingest"))]
ReadKeyAuth = Annotated[ApiKeyContext, Depends(verify_api_key("documents:read"))]


@router.post(
    "/documents/ingest",
    response_model=DocumentCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a PDF document via API key",
)
def ingest_document(
    request: Request,
    background_tasks: BackgroundTasks,
    auth_ctx: IngestKeyAuth,
    db: DBSession,
    file: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=255),
    description: str | None = Form(default=None, max_length=1000),
) -> Document:
    """Programmatic PDF upload endpoint authenticated via X-API-Key (documents:ingest)."""
    document = DocumentService.create_pending_document(
        db,
        current_user=auth_ctx.user,
        file=file,
        title=title,
        description=description,
    )
    request_id = getattr(request.state, "request_id", None)
    background_tasks.add_task(process_document_task, document.id, request_id)
    return document


@router.get(
    "/documents/search",
    response_model=PaginatedResponse[DocumentSummaryResponse],
    status_code=status.HTTP_200_OK,
    summary="Search documents via API key",
)
def search_documents(
    auth_ctx: ReadKeyAuth,
    db: DBSession,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    doc_status: DocumentStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, min_length=1, max_length=200),
) -> PaginatedResponse[DocumentSummaryResponse]:
    """Scoped full-text document search endpoint authenticated via X-API-Key (documents:read)."""
    filters = DocumentFilterParams(status=doc_status, search=search)
    return DocumentService.list_documents(
        db,
        current_user=auth_ctx.user,
        page=page,
        page_size=page_size,
        filters=filters,
    )
