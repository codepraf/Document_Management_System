import math
import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.models.document import Document, DocumentStatus
from app.models.user import User, UserRole
from app.repositories.document_repo import DocumentRepository
from app.schemas.common import PaginatedResponse
from app.schemas.document import (
    DocumentFilterParams,
    DocumentSummaryResponse,
    DocumentUpdateRequest,
)
from app.services.storage_service import StorageService


class DocumentService:
    """Business logic, upload orchestration, and object-level ownership enforcement."""

    @staticmethod
    def ensure_can_upload(current_user: User) -> None:
        """Allow uploads only for 'user' and 'admin' roles."""
        if current_user.role not in (UserRole.USER, UserRole.ADMIN):
            raise PermissionDeniedError("Viewers are not permitted to upload documents")

    @staticmethod
    def authorize_document_read(document: Document, current_user: User) -> Document:
        """Ensure the user owns the document or holds the admin role."""
        if document.owner_id != current_user.id and current_user.role != UserRole.ADMIN:
            raise PermissionDeniedError("You do not have access to this document")
        return document

    @staticmethod
    def authorize_document_write(document: Document, current_user: User) -> Document:
        """Ensure the user has write-capable role privileges and owns the document (or is admin)."""
        if current_user.role == UserRole.VIEWER:
            raise PermissionDeniedError("Viewers have read-only access")

        if document.owner_id != current_user.id and current_user.role != UserRole.ADMIN:
            raise PermissionDeniedError("You do not have permission to modify this document")
        return document

    @classmethod
    def create_pending_document(
        cls,
        db: Session,
        *,
        current_user: User,
        file: UploadFile,
        title: str | None = None,
        description: str | None = None,
    ) -> Document:
        """Validate/store PDF upload and commit a 'pending' record for async extraction."""
        cls.ensure_can_upload(current_user)
        stored = StorageService.save_pdf(file)

        try:
            document = DocumentRepository.create(
                db,
                owner_id=current_user.id,
                original_filename=stored.original_filename,
                stored_path=stored.stored_path,
                content_type=stored.content_type,
                file_size_bytes=stored.file_size_bytes,
                title=title,
                description=description,
                status=DocumentStatus.PENDING,
            )
            # Commit immediately so the background worker's fresh DB session sees the row
            db.commit()
            db.refresh(document)
            return document
        except Exception:
            StorageService.delete_file(stored.stored_path)
            raise

    @staticmethod
    def list_documents(
        db: Session,
        *,
        current_user: User,
        page: int = 1,
        page_size: int = 20,
        filters: DocumentFilterParams | None = None,
    ) -> PaginatedResponse[DocumentSummaryResponse]:
        """List paginated/filtered documents owned by the user (or all for admin)."""
        owner_filter = None if current_user.role == UserRole.ADMIN else current_user.id
        documents, total = DocumentRepository.list_paginated(
            db,
            owner_id=owner_filter,
            page=page,
            page_size=page_size,
            filters=filters,
        )
        total_pages = math.ceil(total / page_size) if total > 0 else 0
        return PaginatedResponse[DocumentSummaryResponse](
            items=[DocumentSummaryResponse.model_validate(doc) for doc in documents],
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    @classmethod
    def get_document(
        cls,
        db: Session,
        *,
        document_id: uuid.UUID,
        current_user: User,
    ) -> Document:
        """Retrieve a single document with extracted text and pages after ownership check."""
        document = DocumentRepository.get_by_id(db, document_id, include_pages=True)
        if document is None:
            raise NotFoundError("Document not found")
        return cls.authorize_document_read(document, current_user)

    @classmethod
    def get_document_status(
        cls,
        db: Session,
        *,
        document_id: uuid.UUID,
        current_user: User,
    ) -> Document:
        """Retrieve processing status for an authorized document."""
        document = DocumentRepository.get_by_id(db, document_id)
        if document is None:
            raise NotFoundError("Document not found")
        return cls.authorize_document_read(document, current_user)

    @classmethod
    def prepare_reprocess(
        cls,
        db: Session,
        *,
        document_id: uuid.UUID,
        current_user: User,
    ) -> Document:
        """Validate state and reset a failed document back to 'pending' for retry."""
        document = DocumentRepository.get_by_id(db, document_id)
        if document is None:
            raise NotFoundError("Document not found")
        cls.authorize_document_write(document, current_user)

        if document.status in (DocumentStatus.PENDING, DocumentStatus.PROCESSING):
            raise ConflictError("Document is already queued or being processed")
        if document.status != DocumentStatus.FAILED:
            raise ConflictError("Only failed documents can be reprocessed")
        if not Path(document.stored_path).exists():
            raise NotFoundError("Stored PDF file is missing on disk")

        document.status = DocumentStatus.PENDING
        document.error_message = None
        db.commit()
        db.refresh(document)
        return document

    @classmethod
    def update_document(
        cls,
        db: Session,
        *,
        document_id: uuid.UUID,
        payload: DocumentUpdateRequest,
        current_user: User,
    ) -> Document:
        """Update editable metadata on an authorized document."""
        document = DocumentRepository.get_by_id(db, document_id)
        if document is None:
            raise NotFoundError("Document not found")
        cls.authorize_document_write(document, current_user)

        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return document
        return DocumentRepository.update_metadata(db, document, updates=updates)

    @classmethod
    def delete_document(
        cls,
        db: Session,
        *,
        document_id: uuid.UUID,
        current_user: User,
    ) -> None:
        """Delete a document record from PostgreSQL and clean up its PDF file on disk."""
        document = DocumentRepository.get_by_id(db, document_id)
        if document is None:
            raise NotFoundError("Document not found")
        cls.authorize_document_write(document, current_user)

        stored_path = document.stored_path
        DocumentRepository.delete(db, document)
        db.commit()
        StorageService.delete_file(stored_path)
