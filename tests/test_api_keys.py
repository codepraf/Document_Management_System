import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.db.session import SessionLocal
from app.main import app
from app.models.api_key import ApiKey
from app.models.document import Document
from app.models.user import User, UserRole
from tests.test_documents import _build_text_pdf_bytes


@pytest.fixture()
def tracked_users():
    """Track test users and remove DB records and stored PDF files after each test."""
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
    email = f"apikey_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongPassword123!"
    tracked_users.append(email)

    reg = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    if role != UserRole.USER:
        with SessionLocal() as db:
            user = db.get(User, uuid.UUID(user_id))
            assert user is not None
            user.role = role
            db.commit()

    return client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).json()["access_token"]


def test_api_key_lifecycle_and_validation(tracked_users):
    client = TestClient(app)
    user_token = _create_user_and_token(client, tracked_users, role=UserRole.USER)
    viewer_token = _create_user_and_token(client, tracked_users, role=UserRole.VIEWER)

    # Viewer cannot create API keys
    assert (
        client.post(
            "/api/v1/api-keys",
            headers={"Authorization": f"Bearer {viewer_token}"},
            json={"name": "Viewer Key", "scopes": ["documents:read"]},
        ).status_code
        == 403
    )

    # Invalid scope and past expiry rejected (422)
    assert (
        client.post(
            "/api/v1/api-keys",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"name": "Bad Scope", "scopes": ["documents:delete"]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/api-keys",
            headers={"Authorization": f"Bearer {user_token}"},
            json={
                "name": "Expired Key",
                "scopes": ["documents:read"],
                "expires_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
            },
        ).status_code
        == 422
    )

    # Create valid key
    create_res = client.post(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"name": "Scanner Integration", "scopes": ["documents:read", "documents:ingest"]},
    )
    assert create_res.status_code == 201
    created = create_res.json()
    assert created["secret_key"].startswith(created["key_prefix"] + "_")
    assert created["key_prefix"].startswith("dmp_live_")
    assert "key_hash" not in created

    # DB stores only HMAC hash, never plaintext secret
    with SessionLocal() as db:
        row = db.get(ApiKey, uuid.UUID(created["id"]))
        assert row is not None
        assert row.key_hash != created["secret_key"]

    # Listing keys never returns secret_key or key_hash
    list_res = client.get(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert list_res.status_code == 200
    items = list_res.json()
    assert len(items) == 1
    assert "secret_key" not in items[0]
    assert "key_hash" not in items[0]
    assert items[0]["last_used_at"] is None


def test_external_ingest_search_scopes_expiry_and_revocation(tracked_users):
    client = TestClient(app)
    owner_token = _create_user_and_token(client, tracked_users, role=UserRole.USER)
    other_token = _create_user_and_token(client, tracked_users, role=UserRole.USER)

    read_only_key = client.post(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"name": "Read Only", "scopes": ["documents:read"]},
    ).json()

    full_key = client.post(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"name": "Ingest and Read", "scopes": ["documents:ingest", "documents:read"]},
    ).json()

    pdf_bytes = _build_text_pdf_bytes(["External Scanner Invoice 2026"])

    # 1. Missing or invalid X-API-Key -> 401
    assert client.get("/api/v1/external/documents/search").status_code == 401
    assert (
        client.get(
            "/api/v1/external/documents/search",
            headers={"X-API-Key": "dmp_live_deadbeef_invalidsecret"},
        ).status_code
        == 401
    )

    # 2. Scope enforcement: read-only key cannot ingest (403)
    denied_ingest = client.post(
        "/api/v1/external/documents/ingest",
        headers={"X-API-Key": read_only_key["secret_key"]},
        files={"file": ("invoice.pdf", pdf_bytes, "application/pdf")},
    )
    assert denied_ingest.status_code == 403

    # 3. Valid ingest key -> 202 Accepted, background task parses PDF, updates last_used_at
    ingest_res = client.post(
        "/api/v1/external/documents/ingest",
        headers={"X-API-Key": full_key["secret_key"]},
        data={"title": "Automated Invoice"},
        files={"file": ("invoice_2026.pdf", pdf_bytes, "application/pdf")},
    )
    assert ingest_res.status_code == 202
    assert ingest_res.json()["status"] == "pending"

    # Search via external API using read-only key finds the processed document
    search_res = client.get(
        "/api/v1/external/documents/search?search=Invoice",
        headers={"X-API-Key": read_only_key["secret_key"]},
    )
    assert search_res.status_code == 200
    assert search_res.json()["total"] == 1
    assert search_res.json()["items"][0]["original_filename"] == "invoice_2026.pdf"

    # Verify last_used_at was updated in DB
    listed = client.get(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {owner_token}"},
    ).json()
    assert all(k["last_used_at"] is not None for k in listed)

    # 4. Expired key rejected (401)
    with SessionLocal() as db:
        row = db.get(ApiKey, uuid.UUID(read_only_key["id"]))
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(seconds=10)
        db.commit()

    assert (
        client.get(
            "/api/v1/external/documents/search",
            headers={"X-API-Key": read_only_key["secret_key"]},
        ).status_code
        == 401
    )

    # 5. Non-owner cannot revoke another user's API key (403)
    assert (
        client.delete(
            f"/api/v1/api-keys/{full_key['id']}",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )

    # 6. Owner revokes key -> immediately rejected (401)
    revoke_res = client.delete(
        f"/api/v1/api-keys/{full_key['id']}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert revoke_res.status_code == 200

    assert (
        client.get(
            "/api/v1/external/documents/search",
            headers={"X-API-Key": full_key["secret_key"]},
        ).status_code
        == 401
    )
