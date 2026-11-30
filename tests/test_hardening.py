import logging
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.core.config import settings
from app.core.logging import RequestIdFilter
from app.db.session import SessionLocal
from app.main import app
from app.models.document import Document
from app.models.user import User
from tests.test_documents import _build_text_pdf_bytes


@pytest.fixture()
def tracked_users():
    """Track test users and remove DB records and stored files after each test."""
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


def test_security_headers_and_cors_allowlist():
    client = TestClient(app)

    allowed_res = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed_res.headers.get("access-control-allow-origin") == "http://localhost:3000"

    disallowed_res = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in disallowed_res.headers

    get_res = client.get("/api/v1/health", headers={"X-Request-ID": "sec-hdr-1"})
    assert get_res.headers["X-Request-ID"] == "sec-hdr-1"
    assert get_res.headers["X-Content-Type-Options"] == "nosniff"
    assert get_res.headers["X-Frame-Options"] == "DENY"
    assert get_res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"


def test_rate_limiting_on_login_and_external_endpoints(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN_PER_MINUTE", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_EXTERNAL_PER_MINUTE", 2)

    # First 2 login attempts reach auth logic (401), 3rd hits 429 rate limit
    for _ in range(2):
        r = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong"},
        )
        assert r.status_code == 401

    limited_login = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrong"},
    )
    assert limited_login.status_code == 429
    assert limited_login.json()["error_code"] == "RATE_LIMIT_EXCEEDED"
    assert int(limited_login.headers["Retry-After"]) >= 1

    # First 2 external attempts reach API key guard (401), 3rd hits 429
    for _ in range(2):
        assert client.get("/api/v1/external/documents/search").status_code == 401

    limited_ext = client.get("/api/v1/external/documents/search")
    assert limited_ext.status_code == 429
    assert limited_ext.json()["error_code"] == "RATE_LIMIT_EXCEEDED"


def test_request_id_traces_into_background_task_logs(tracked_users, caplog):
    client = TestClient(app)
    email = f"trace_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongPassword123!"
    tracked_users.append(email)

    client.post("/api/v1/auth/register", json={"email": email, "password": password})
    token = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).json()["access_token"]

    req_filter = RequestIdFilter()
    caplog.handler.addFilter(req_filter)
    try:
        with caplog.at_level(logging.INFO):
            res = client.post(
                "/api/v1/documents",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-Request-ID": "trace-bg-999",
                },
                files={"file": ("traced.pdf", _build_text_pdf_bytes(["Traced"]), "application/pdf")},
            )
            assert res.status_code == 202

        bg_records = [
            rec
            for rec in caplog.records
            if rec.name == "app.tasks.document_tasks"
        ]
        assert len(bg_records) >= 1
        assert all(getattr(rec, "request_id", None) == "trace-bg-999" for rec in bg_records)
    finally:
        caplog.handler.removeFilter(req_filter)


def test_openapi_documents_tags_security_schemes_and_error_models():
    client = TestClient(app)
    schema = client.get("/openapi.json").json()

    tag_names = {t["name"] for t in schema["tags"]}
    assert {
        "System",
        "Authentication",
        "Users",
        "Documents",
        "API Keys",
        "External Integrations",
    }.issubset(tag_names)

    security_schemes = schema["components"]["securitySchemes"]
    assert "OAuth2PasswordBearer" in security_schemes
    assert "APIKeyHeader" in security_schemes
    assert security_schemes["APIKeyHeader"]["name"] == "X-API-Key"

    # Documented error responses on protected routes
    doc_get_responses = schema["paths"]["/api/v1/documents/{document_id}"]["get"]["responses"]
    for code in ("401", "403", "404", "422"):
        assert code in doc_get_responses
