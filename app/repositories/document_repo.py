import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, load_only, selectinload

from app.models.document import Document, DocumentPage, DocumentStatus
from app.schemas.document import DocumentFilterParams, DocumentSortBy, SortOrder

_SORT_COLUMNS = {
    DocumentSortBy.CREATED_AT: Document.created_at,
    DocumentSortBy.UPDATED_AT: Document.updated_at,
    DocumentSortBy.ORIGINAL_FILENAME: Document.original_filename,
    DocumentSortBy.FILE_SIZE_BYTES: Document.file_size_bytes,
    DocumentSortBy.STATUS: Document.status,
}


class DocumentRepository:
    """Database persistence and optimized query operations for Document records."""

    @staticmethod
    def create(
        db: Session,
        *,
        owner_id: uuid.UUID,
        original_filename: str,
        stored_path: str,
        content_type: str,
        file_size_bytes: int,
        title: str | None = None,
        description: str | None = None,
        status: DocumentStatus = DocumentStatus.PENDING,
    ) -> Document:
        document = Document(
            owner_id=owner_id,
            title=title,
            description=description,
            original_filename=original_filename,
            stored_path=stored_path,
            content_type=content_type,
            file_size_bytes=file_size_bytes,
            status=status,
        )
        db.add(document)
        db.flush()
        db.refresh(document)
        return document

    @staticmethod
    def get_by_id(
        db: Session,
        document_id: uuid.UUID,
        *,
        include_pages: bool = False,
        include_owner: bool = False,
    ) -> Document | None:
        stmt = select(Document).where(Document.id == document_id)
        if include_pages:
            stmt = stmt.options(selectinload(Document.pages))
        if include_owner:
            stmt = stmt.options(joinedload(Document.owner))
        return db.scalar(stmt)

    @staticmethod
    def list_paginated(
        db: Session,
        *,
        owner_id: uuid.UUID | None,
        page: int,
        page_size: int,
        filters: DocumentFilterParams | None = None,
    ) -> tuple[list[Document], int]:
        active_filters = filters or DocumentFilterParams()
        conditions = []

        if owner_id is not None:
            conditions.append(Document.owner_id == owner_id)

        if active_filters.status is not None:
            conditions.append(Document.status == active_filters.status)

        if active_filters.created_after is not None:
            conditions.append(Document.created_at >= active_filters.created_after)

        if active_filters.created_before is not None:
            conditions.append(Document.created_at <= active_filters.created_before)

        if active_filters.search:
            search_term = active_filters.search.strip()
            if search_term:
                ts_query = func.websearch_to_tsquery("english", search_term)
                conditions.append(Document.search_vector.op("@@")(ts_query))

        count_stmt = select(func.count()).select_from(Document)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
        total = db.scalar(count_stmt) or 0

        sort_column = _SORT_COLUMNS[active_filters.sort_by]
        order_expr = (
            sort_column.asc()
            if active_filters.sort_order == SortOrder.ASC
            else sort_column.desc()
        )

        # Explicit column projection: exclude heavy extracted_text, error_message, stored_path, search_vector
        list_stmt = (
            select(Document)
            .options(
                load_only(
                    Document.id,
                    Document.owner_id,
                    Document.title,
                    Document.description,
                    Document.original_filename,
                    Document.content_type,
                    Document.file_size_bytes,
                    Document.status,
                    Document.page_count,
                    Document.created_at,
                    Document.updated_at,
                )
            )
            .order_by(order_expr, Document.id.desc())
        )
        if conditions:
            list_stmt = list_stmt.where(*conditions)

        offset = (page - 1) * page_size
        documents = list(db.scalars(list_stmt.offset(offset).limit(page_size)).all())
        return documents, int(total)

    @staticmethod
    def update_metadata(
        db: Session,
        document: Document,
        *,
        updates: dict[str, Any],
    ) -> Document:
        for field, value in updates.items():
            setattr(document, field, value)
        db.flush()
        db.refresh(document)
        return document

    @staticmethod
    def save_parse_result(
        db: Session,
        document: Document,
        *,
        page_count: int,
        extracted_text: str,
        pages: list[tuple[int, str]],
    ) -> Document:
        document.pages.clear()
        db.flush()

        for page_number, content in pages:
            document.pages.append(
                DocumentPage(page_number=page_number, content=content)
            )

        document.status = DocumentStatus.COMPLETED
        document.page_count = page_count
        document.extracted_text = extracted_text
        document.error_message = None
        db.flush()
        db.refresh(document)
        return document

    @staticmethod
    def mark_failed(
        db: Session,
        document: Document,
        *,
        error_message: str,
    ) -> Document:
        document.status = DocumentStatus.FAILED
        document.error_message = error_message
        db.flush()
        db.refresh(document)
        return document

    @staticmethod
    def delete(db: Session, document: Document) -> None:
        db.delete(document)
        db.flush()
