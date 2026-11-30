import logging
import uuid
from pathlib import Path

from app.core.logging import request_id_ctx
from app.db.session import SessionLocal
from app.models.document import DocumentStatus
from app.repositories.document_repo import DocumentRepository
from app.services.pdf_parser import PDFParseError, PDFParser

logger = logging.getLogger(__name__)


def process_document_task(
    document_id: uuid.UUID,
    request_id: str | None = None,
) -> None:
    """Extract PDF text in a background task using an isolated database session."""
    token = request_id_ctx.set(request_id or "-")
    try:
        logger.info("Starting background PDF extraction [document_id=%s]", document_id)

        with SessionLocal() as db:
            document = DocumentRepository.get_by_id(db, document_id, include_pages=True)
            if document is None:
                logger.warning(
                    "Document not found for background processing [document_id=%s]",
                    document_id,
                )
                return

            document.status = DocumentStatus.PROCESSING
            document.error_message = None
            db.commit()

            stored_path = Path(document.stored_path)
            if not stored_path.exists():
                DocumentRepository.mark_failed(
                    db,
                    document,
                    error_message="Stored PDF file could not be located for processing",
                )
                db.commit()
                return

            try:
                parsed = PDFParser.parse(stored_path)
                DocumentRepository.save_parse_result(
                    db,
                    document,
                    page_count=parsed.page_count,
                    extracted_text=parsed.extracted_text,
                    pages=parsed.pages,
                )
                db.commit()
                logger.info(
                    "Completed background PDF extraction [document_id=%s, pages=%s]",
                    document_id,
                    parsed.page_count,
                )
            except PDFParseError as exc:
                DocumentRepository.mark_failed(
                    db,
                    document,
                    error_message=str(exc),
                )
                db.commit()
                logger.warning(
                    "PDF extraction failed [document_id=%s, reason=%s]",
                    document_id,
                    exc,
                )
            except Exception as exc:
                db.rollback()
                logger.exception(
                    "Unexpected error during PDF extraction [document_id=%s]: %s",
                    document_id,
                    exc,
                )
                refreshed = DocumentRepository.get_by_id(db, document_id)
                if refreshed is not None:
                    DocumentRepository.mark_failed(
                        db,
                        refreshed,
                        error_message="Unexpected error during PDF processing",
                    )
                    db.commit()
    finally:
        request_id_ctx.reset(token)
