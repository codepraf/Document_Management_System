import io
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import delete

from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models.document import Document
from app.models.user import User, UserRole
from app.services.pdf_parser import PDFParseError, PDFParser


def _build_text_pdf_bytes(pages_text: list[str]) -> bytes:
    """Construct a valid minimal multi-page PDF with extractable text streams."""
    objects: list[bytes] = []

    # 1: Catalog, 2: Pages, 3: Font Helvetica
    page_obj_ids = []
    next_id = 4
    for _ in pages_text:
        page_obj_ids.append(next_id)
        next_id += 2  # Page obj + Contents stream obj

    kids = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(pages_text)} >>\nendobj\n".encode()
    )
    objects.append(
        b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    )

    for idx, text in enumerate(pages_text):
        page_id = page_obj_ids[idx]
        content_id = page_id + 1
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n".encode()
        )
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode()
            + stream
            + b"\nendstream\nendobj\n"
        )

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)

    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode())
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode())
    buf.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return buf.getvalue()


def _build_blank_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _build_encrypted_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret123")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture()
def tracked_resources():
    """Track test users and remove both their DB records and uploaded files after each test."""
    emails: list[str] = []
    yield emails
    if emails:
        with SessionLocal() as db:
            user_ids = [
                row[0]
                for row in db.query(User.id).filter(User.email.in_(emails)).all()
            ]
            if user_ids:
                paths = [
                    row[0]
                    for row in db.query(Document.stored_path)
                    .filter(Document.owner_id.in_(user_ids))
                    .all()
                ]
                for p in paths:
                    Path(p).unlink(missing_ok=True)
            db.execute(delete(User).where(User.email.in_(emails)))
            db.commit()


def _create_user_and_token(
    client: TestClient,
    tracked_emails: list[str],
    *,
    role: UserRole = UserRole.USER,
) -> tuple[str, str]:
    email = f"doc_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongPassword123!"
    tracked_emails.append(email)

    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
    )
    assert res.status_code == 201
    user_id = res.json()["id"]

    if role != UserRole.USER:
        with SessionLocal() as db:
            user = db.get(User, uuid.UUID(user_id))
            assert user is not None
            user.role = role
            db.commit()

    token = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    ).json()["access_token"]
    return user_id, token


def test_pdf_parser_handles_valid_blank_encrypted_and_corrupt(tmp_path):
    valid_path = tmp_path / "valid.pdf"
    valid_path.write_bytes(_build_text_pdf_bytes(["Page One Hello", "Page Two World"]))
    parsed = PDFParser.parse(valid_path)
    assert parsed.page_count == 2
    assert "Page One Hello" in parsed.extracted_text
    assert "Page Two World" in parsed.extracted_text
    assert len(parsed.pages) == 2

    blank_path = tmp_path / "blank.pdf"
    blank_path.write_bytes(_build_blank_pdf_bytes())
    blank_parsed = PDFParser.parse(blank_path)
    assert blank_parsed.page_count == 1
    assert blank_parsed.extracted_text == ""

    encrypted_path = tmp_path / "encrypted.pdf"
    encrypted_path.write_bytes(_build_encrypted_pdf_bytes())
    with pytest.raises(PDFParseError, match="Encrypted"):
        PDFParser.parse(encrypted_path)

    corrupt_path = tmp_path / "corrupt.pdf"
    corrupt_path.write_bytes(b"%PDF-1.4\nnot-actually-valid-pdf-objects")
    with pytest.raises(PDFParseError):
        PDFParser.parse(corrupt_path)


def test_upload_validation_rejects_bad_files(tracked_resources, monkeypatch):
    client = TestClient(app)
    _, token = _create_user_and_token(client, tracked_resources)
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Wrong extension
    bad_ext = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("notes.txt", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert bad_ext.status_code == 415

    # 2. Wrong Content-Type
    bad_mime = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("notes.pdf", b"%PDF-1.4 fake", "text/plain")},
    )
    assert bad_mime.status_code == 415

    # 3. Spoofed .pdf with non-%PDF- magic bytes
    bad_magic = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("virus.pdf", b"MZ\x90\x00not-a-pdf", "application/pdf")},
    )
    assert bad_magic.status_code == 415

    # 4. Empty file
    empty_file = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert empty_file.status_code == 400

    # 5. Oversized file
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 1)
    too_big = client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("big.pdf", b"%PDF-" + b"x" * (1024 * 1024 + 10), "application/pdf")},
    )
    assert too_big.status_code == 400


def test_document_crud_ownership_and_cleanup(tracked_resources):
    client = TestClient(app)
    _, owner_token = _create_user_and_token(client, tracked_resources, role=UserRole.USER)
    _, other_token = _create_user_and_token(client, tracked_resources, role=UserRole.USER)
    _, viewer_token = _create_user_and_token(client, tracked_resources, role=UserRole.VIEWER)
    _, admin_token = _create_user_and_token(client, tracked_resources, role=UserRole.ADMIN)

    pdf_bytes = _build_text_pdf_bytes(["FastAPI PostgreSQL Demo"])

    # Viewer cannot upload
    viewer_upload = client.post(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {viewer_token}"},
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
    )
    assert viewer_upload.status_code == 403

    # Owner uploads with traversal-style filename -> returns 202 pending immediately
    upload_res = client.post(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {owner_token}"},
        data={"title": "Project Spec", "description": "Initial version"},
        files={"file": ("../../secret_spec.pdf", pdf_bytes, "application/pdf")},
    )
    assert upload_res.status_code == 202
    created = upload_res.json()
    doc_id = created["id"]
    assert created["original_filename"] == "secret_spec.pdf"
    assert created["status"] == "pending"
    assert "extracted_text" not in created
    assert "stored_path" not in created

    # BackgroundTasks runs after response in TestClient -> status & detail show completed
    status_res = client.get(
        f"/api/v1/documents/{doc_id}/status",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "completed"
    assert status_res.json()["page_count"] == 1

    detail_res = client.get(
        f"/api/v1/documents/{doc_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert detail_res.status_code == 200
    doc = detail_res.json()
    assert doc["status"] == "completed"
    assert doc["page_count"] == 1
    assert "FastAPI PostgreSQL Demo" in doc["extracted_text"]
    assert "stored_path" not in doc

    with SessionLocal() as db:
        db_doc = db.get(Document, uuid.UUID(doc_id))
        assert db_doc is not None
        stored_path = Path(db_doc.stored_path)
        assert stored_path.exists()
        assert stored_path.name != "secret_spec.pdf"

    # List documents: owner sees it (without extracted_text), other user does not, admin sees it
    owner_list = client.get(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {owner_token}"},
    ).json()
    assert owner_list["total"] == 1
    assert "extracted_text" not in owner_list["items"][0]

    other_list = client.get(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {other_token}"},
    ).json()
    assert other_list["total"] == 0

    admin_list = client.get(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert any(item["id"] == doc_id for item in admin_list["items"])

    # Get document: owner & admin allowed, other user forbidden
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    # Update metadata: other user & viewer blocked, owner succeeds
    assert (
        client.patch(
            f"/api/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {other_token}"},
            json={"title": "Hijacked"},
        ).status_code
        == 403
    )
    patch_res = client.patch(
        f"/api/v1/documents/{doc_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"title": "Updated Spec"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["title"] == "Updated Spec"

    # Encrypted PDF upload returns 202 pending, then background worker marks status='failed'
    enc_res = client.post(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {owner_token}"},
        files={"file": ("locked.pdf", _build_encrypted_pdf_bytes(), "application/pdf")},
    )
    assert enc_res.status_code == 202
    enc_id = enc_res.json()["id"]
    assert enc_res.json()["status"] == "pending"

    enc_status = client.get(
        f"/api/v1/documents/{enc_id}/status",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert enc_status.status_code == 200
    assert enc_status.json()["status"] == "failed"
    assert "Encrypted" in enc_status.json()["error_message"]

    # Delete document: removes DB record and physical PDF file
    del_res = client.delete(
        f"/api/v1/documents/{doc_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert del_res.status_code == 200
    assert not stored_path.exists()
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 404
    )
