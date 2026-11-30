import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.db.session import SessionLocal
from app.main import app
from app.models.document import Document, DocumentStatus
from app.models.user import User, UserRole
from app.services.pdf_parser import ParsedPDFResult, PDFParser
from app.tasks.document_tasks import process_document_task
from tests.test_documents import _build_text_pdf_bytes


@pytest.fixture()
def tracked_users():
    """Track test users and remove their DB records and PDF files after each test."""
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
    tracked_users: list[str],
    *,
    role: UserRole = UserRole.USER,
) -> str:
    email = f"bg_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongPassword123!"
    tracked_users.append(email)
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

    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    ).json()["access_token"]


def test_reprocess_failed_document_transitions_to_completed(tracked_users, monkeypatch):
    client = TestClient(app)
    owner_token = _create_user_and_token(client, tracked_users, role=UserRole.USER)
    other_token = _create_user_and_token(client, tracked_users, role=UserRole.USER)
    viewer_token = _create_user_and_token(client, tracked_users, role=UserRole.VIEWER)

    # Simulate transient unexpected crash during initial background parse
    def _boom(_path):
        raise RuntimeError("sensitive internal pdf library crash")

    monkeypatch.setattr(PDFParser, "parse", staticmethod(_boom))

    pdf_bytes = _build_text_pdf_bytes(["Recovered PDF Text"])
    upload_res = client.post(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {owner_token}"},
        files={"file": ("retry_me.pdf", pdf_bytes, "application/pdf")},
    )
    assert upload_res.status_code == 202
    doc_id = upload_res.json()["id"]

    # Background task caught unexpected exception and recorded sanitized error_message
    status_res = client.get(
        f"/api/v1/documents/{doc_id}/status",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "failed"
    assert status_res.json()["error_message"] == "Unexpected error during PDF processing"
    assert "sensitive" not in status_res.json()["error_message"]

    # Non-owner and viewer cannot check status or reprocess
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/status",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/documents/{doc_id}/reprocess",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/documents/{doc_id}/reprocess",
            headers={"Authorization": f"Bearer {viewer_token}"},
        ).status_code
        == 403
    )

    # Restore working parser and reprocess
    monkeypatch.setattr(
        PDFParser,
        "parse",
        staticmethod(
            lambda _path: ParsedPDFResult(
                page_count=1,
                extracted_text="Recovered PDF Text",
                pages=[(1, "Recovered PDF Text")],
                metadata={},
            )
        ),
    )

    reprocess_res = client.post(
        f"/api/v1/documents/{doc_id}/reprocess",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert reprocess_res.status_code == 202
    assert reprocess_res.json()["status"] == "pending"

    # Poll status & check detail after background task finishes
    after_status = client.get(
        f"/api/v1/documents/{doc_id}/status",
        headers={"Authorization": f"Bearer {owner_token}"},
    ).json()
    assert after_status["status"] == "completed"
    assert after_status["error_message"] is None

    # Reprocessing an already completed document returns 409 Conflict
    conflict_res = client.post(
        f"/api/v1/documents/{doc_id}/reprocess",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert conflict_res.status_code == 409


def test_background_task_handles_missing_document_and_missing_file(tracked_users):
    # Missing document UUID should return cleanly without raising
    process_document_task(uuid.uuid4(), request_id="missing-doc-test")

    client = TestClient(app)
    token = _create_user_and_token(client, tracked_users, role=UserRole.USER)
    pdf_bytes = _build_text_pdf_bytes(["Hello"])
    doc_id = client.post(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("vanishing.pdf", pdf_bytes, "application/pdf")},
    ).json()["id"]

    # Remove file on disk and reset status to failed -> task handles missing binary safely
    with SessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        assert doc is not None
        Path(doc.stored_path).unlink(missing_ok=True)
        doc.status = DocumentStatus.PENDING
        db.commit()

    process_document_task(uuid.UUID(doc_id), request_id="missing-file-test")

    with SessionLocal() as db:
        doc = db.get(Document, uuid.UUID(doc_id))
        assert doc is not None
        assert doc.status == DocumentStatus.FAILED
        assert "missing" in (doc.error_message or "").lower() or "located" in (doc.error_message or "").lower()
