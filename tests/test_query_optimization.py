import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, text

from app.db.session import SessionLocal, engine
from app.main import app
from app.models.document import Document
from app.models.user import User
from app.repositories.document_repo import DocumentRepository
from tests.test_documents import _build_encrypted_pdf_bytes, _build_text_pdf_bytes


@pytest.fixture()
def tracked_users():
    """Track test users and clean up DB records and stored files after each test."""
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


def _create_user_and_token(client: TestClient, tracked_users: list[str]) -> tuple[uuid.UUID, str]:
    email = f"opt_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongPassword123!"
    tracked_users.append(email)
    reg = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 201
    token = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).json()["access_token"]
    return uuid.UUID(reg.json()["id"]), token


def test_pagination_filtering_sorting_and_full_text_search(tracked_users):
    client = TestClient(app)
    _, token = _create_user_and_token(client, tracked_users)
    headers = {"Authorization": f"Bearer {token}"}

    # Upload 3 completed PDFs and 1 failed encrypted PDF
    client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("alpha_architecture.pdf", _build_text_pdf_bytes(["FastAPI microservices running smoothly"]), "application/pdf")},
    )
    client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("beta_database.pdf", _build_text_pdf_bytes(["PostgreSQL GIN index optimization"]), "application/pdf")},
    )
    client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("gamma_guide.pdf", _build_text_pdf_bytes(["General onboarding manual"]), "application/pdf")},
    )
    client.post(
        "/api/v1/documents",
        headers=headers,
        files={"file": ("delta_locked.pdf", _build_encrypted_pdf_bytes(), "application/pdf")},
    )

    # 1. Pagination metadata
    page1 = client.get("/api/v1/documents?page=1&page_size=2", headers=headers).json()
    assert page1["total"] == 4
    assert page1["total_pages"] == 2
    assert len(page1["items"]) == 2

    page2 = client.get("/api/v1/documents?page=2&page_size=2", headers=headers).json()
    assert len(page2["items"]) == 2

    # 2. Status filtering
    failed_only = client.get("/api/v1/documents?status=failed", headers=headers).json()
    assert failed_only["total"] == 1
    assert failed_only["items"][0]["original_filename"] == "delta_locked.pdf"

    # 3. Native PostgreSQL Full-Text Search (matches extracted_text + English stemming)
    fts_content = client.get("/api/v1/documents?search=optimized", headers=headers).json()
    assert fts_content["total"] == 1
    assert fts_content["items"][0]["original_filename"] == "beta_database.pdf"

    # Full-text search also matches original_filename
    fts_filename = client.get("/api/v1/documents?search=gamma_guide", headers=headers).json()
    assert fts_filename["total"] == 1
    assert fts_filename["items"][0]["original_filename"] == "gamma_guide.pdf"

    # 4. Sorting by original_filename ASC
    sorted_asc = client.get(
        "/api/v1/documents?sort_by=original_filename&sort_order=asc",
        headers=headers,
    ).json()
    names = [item["original_filename"] for item in sorted_asc["items"]]
    assert names == sorted(names)

    # 5. Date range validation & filtering
    now = datetime.now(UTC)
    future = (now + timedelta(days=1)).isoformat()
    past = (now - timedelta(days=1)).isoformat()

    in_range = client.get(
        "/api/v1/documents",
        headers=headers,
        params={"created_after": past, "created_before": future},
    )
    assert in_range.status_code == 200
    assert in_range.json()["total"] == 4

    bad_range = client.get(
        "/api/v1/documents",
        headers=headers,
        params={"created_after": future, "created_before": past},
    )
    assert bad_range.status_code == 422


def test_column_projection_selectinload_and_explain_analyze(tracked_users):
    client = TestClient(app)
    owner_id, token = _create_user_and_token(client, tracked_users)
    headers = {"Authorization": f"Bearer {token}"}

    upload_res = client.post(
        "/api/v1/documents",
        headers=headers,
        files={
            "file": (
                "multi_page.pdf",
                _build_text_pdf_bytes(["Page 1 FastAPI", "Page 2 Postgres", "Page 3 Indexes"]),
                "application/pdf",
            )
        },
    )
    doc_id = uuid.UUID(upload_res.json()["id"])

    executed_sql: list[str] = []

    def _capture_sql(_conn, _cursor, statement, _params, _context, _executemany):
        executed_sql.append(statement)

    event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        with SessionLocal() as db:
            # 1. Verify list_paginated projects out heavy extracted_text and search_vector columns
            executed_sql.clear()
            docs, total = DocumentRepository.list_paginated(
                db, owner_id=owner_id, page=1, page_size=20
            )
            assert total == 1
            assert len(docs) == 1
            select_queries = [q for q in executed_sql if "FROM documents" in q and "count(" not in q.lower()]
            assert len(select_queries) == 1
            assert "extracted_text" not in select_queries[0]
            assert "search_vector" not in select_queries[0]

            # 2. Verify get_by_id with include_pages=True avoids N+1 queries (2 queries total for 3 pages)
            executed_sql.clear()
            doc = DocumentRepository.get_by_id(db, doc_id, include_pages=True)
            assert doc is not None
            assert len(doc.pages) == 3
            assert len(executed_sql) == 2

            # 3. Verify PostgreSQL planner uses both composite B-Tree and GIN indexes
            db.execute(text("SET LOCAL enable_seqscan = off"))
            btree_plan = "\n".join(
                row[0]
                for row in db.execute(
                    text(
                        "EXPLAIN ANALYZE SELECT id, original_filename, status, created_at "
                        "FROM documents WHERE owner_id = :owner_id AND status = 'completed' "
                        "ORDER BY created_at DESC LIMIT 20"
                    ),
                    {"owner_id": str(owner_id)},
                )
            )
            assert "ix_documents_owner_status_created_desc" in btree_plan

            gin_plan = "\n".join(
                row[0]
                for row in db.execute(
                    text(
                        "EXPLAIN ANALYZE SELECT id, original_filename "
                        "FROM documents WHERE search_vector @@ websearch_to_tsquery('english', 'postgres')"
                    )
                )
            )
            assert "ix_documents_search_vector" in gin_plan
            db.rollback()
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)
