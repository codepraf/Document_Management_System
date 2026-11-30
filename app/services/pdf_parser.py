from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError


class PDFParseError(Exception):
    """Raised when a PDF cannot be parsed due to encryption or corruption."""


@dataclass(frozen=True)
class ParsedPDFResult:
    """Structured extraction output returned by PDFParser."""

    page_count: int
    extracted_text: str
    pages: list[tuple[int, str]]
    metadata: dict[str, str]


def _sanitize_text(raw: str | None) -> str:
    """Strip NUL bytes rejected by PostgreSQL TEXT columns."""
    if not raw:
        return ""
    return raw.replace("\x00", "").strip()


class PDFParser:
    """Adapter wrapping pypdf to isolate PDF extraction behind a clean interface."""

    @staticmethod
    def parse(file_path: str | Path) -> ParsedPDFResult:
        """Extract page count, per-page text, full text, and metadata from a PDF file."""
        try:
            reader = PdfReader(str(file_path))
        except (PdfReadError, OSError, ValueError, EOFError) as exc:
            raise PDFParseError("PDF file is corrupted or unreadable") from exc

        if reader.is_encrypted:
            raise PDFParseError("Encrypted or password-protected PDFs are not supported")

        pages: list[tuple[int, str]] = []
        non_empty_chunks: list[str] = []

        try:
            for page_number, page in enumerate(reader.pages, start=1):
                page_text = _sanitize_text(page.extract_text())
                pages.append((page_number, page_text))
                if page_text:
                    non_empty_chunks.append(page_text)
        except (PdfReadError, OSError, ValueError, KeyError, IndexError) as exc:
            raise PDFParseError("Failed to extract text from PDF pages") from exc

        raw_meta = reader.metadata or {}
        metadata = {
            str(key).lstrip("/"): _sanitize_text(str(val))
            for key, val in raw_meta.items()
            if val is not None
        }

        return ParsedPDFResult(
            page_count=len(pages),
            extracted_text="\n\n".join(non_empty_chunks),
            pages=pages,
            metadata=metadata,
        )
