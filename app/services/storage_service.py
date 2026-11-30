import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile, status

from app.core.config import settings
from app.core.exceptions import InvalidFileError

ALLOWED_PDF_CONTENT_TYPES = frozenset({"application/pdf", "application/x-pdf"})
PDF_MAGIC_BYTES = b"%PDF-"
_CHUNK_SIZE = 64 * 1024


@dataclass(frozen=True)
class StoredFileResult:
    """Metadata returned after validating and writing an uploaded PDF to disk."""

    original_filename: str
    stored_path: str
    content_type: str
    file_size_bytes: int


class StorageService:
    """Hardened local file storage with extension, MIME, magic-byte, and size validation."""

    @staticmethod
    def save_pdf(
        upload_file: UploadFile,
        *,
        upload_dir: Path | None = None,
    ) -> StoredFileResult:
        """Validate a PDF upload and persist it under a generated UUID filename."""
        raw_filename = (upload_file.filename or "").strip()
        safe_original_name = Path(raw_filename).name
        if not safe_original_name or Path(safe_original_name).suffix.lower() != ".pdf":
            raise InvalidFileError(
                "Only .pdf files are supported",
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        content_type = (upload_file.content_type or "").lower()
        if content_type not in ALLOWED_PDF_CONTENT_TYPES:
            raise InvalidFileError(
                "Invalid Content-Type; expected application/pdf",
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        max_bytes = settings.max_upload_size_bytes
        chunks: list[bytes] = []
        total_bytes = 0

        upload_file.file.seek(0)
        while True:
            chunk = upload_file.file.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise InvalidFileError(
                    f"File exceeds maximum allowed size of {settings.MAX_UPLOAD_SIZE_MB} MB",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            chunks.append(chunk)

        if total_bytes == 0:
            raise InvalidFileError(
                "Uploaded PDF file is empty",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        data = b"".join(chunks)
        if not data.startswith(PDF_MAGIC_BYTES):
            raise InvalidFileError(
                "File content does not match a valid PDF signature",
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        target_dir = (upload_dir or settings.UPLOAD_DIR).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)

        target_path = (target_dir / f"{uuid.uuid4()}.pdf").resolve()
        if not target_path.is_relative_to(target_dir):
            raise InvalidFileError("Invalid storage target path")

        target_path.write_bytes(data)

        return StoredFileResult(
            original_filename=safe_original_name,
            stored_path=str(target_path),
            content_type=content_type,
            file_size_bytes=total_bytes,
        )

    @staticmethod
    def delete_file(stored_path: str) -> None:
        """Delete a stored PDF binary if it exists on disk."""
        if not stored_path:
            return
        Path(stored_path).unlink(missing_ok=True)
