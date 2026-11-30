import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.core.security import decode_jwt_token
from app.db.session import SessionLocal
from app.main import app
from app.models.user import User


@pytest.fixture()
def created_emails():
    """Track test user emails created in PostgreSQL and clean them up after each test."""
    emails: list[str] = []
    yield emails
    if emails:
        with SessionLocal() as db:
            db.execute(delete(User).where(User.email.in_(emails)))
            db.commit()


def _unique_email() -> str:
    return f"auth_test_{uuid.uuid4().hex[:10]}@example.com"


def test_register_and_duplicate_email_conflict(created_emails):
    client = TestClient(app)
    email = _unique_email()
    created_emails.append(email)

    res = client.post(
        "/api/v1/auth/register",
        json={"email": email.upper(), "password": "StrongPassword123!", "full_name": "Alice"},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["email"] == email
    assert body["role"] == "user"
    assert body["is_active"] is True
    assert "hashed_password" not in body

    dup = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!"},
    )
    assert dup.status_code == 409
    assert dup.json()["error_code"] == "CONFLICT"


def test_login_success_and_invalid_credentials(created_emails):
    client = TestClient(app)
    email = _unique_email()
    created_emails.append(email)
    password = "StrongPassword123!"

    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password},
        ).status_code
        == 201
    )

    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login_res.status_code == 200
    tokens = login_res.json()
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] > 0

    access_claims = decode_jwt_token(tokens["access_token"], expected_type="access")
    refresh_claims = decode_jwt_token(tokens["refresh_token"], expected_type="refresh")
    assert access_claims["role"] == "user"
    assert access_claims["sub"] == refresh_claims["sub"]

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.json()["error_code"] == "AUTHENTICATION_ERROR"


def test_protected_route_rejects_missing_forged_refresh_and_inactive_tokens(created_emails):
    client = TestClient(app)
    email = _unique_email()
    created_emails.append(email)
    password = "StrongPassword123!"

    client.post("/api/v1/auth/register", json={"email": email, "password": password})
    tokens = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    ).json()

    # 1. Missing token
    no_auth = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert no_auth.status_code == 401

    # 2. Forged token
    bad_auth = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": "Bearer not-a-real-jwt"},
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert bad_auth.status_code == 401

    # 3. Refresh token supplied where access token is required
    wrong_type = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert wrong_type.status_code == 401

    # 4. Deactivated user rejected even with valid unexpired access token
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one()
        user.is_active = False
        db.commit()

    inactive_res = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert inactive_res.status_code == 401


def test_refresh_rotation_and_replay_detection(created_emails):
    client = TestClient(app)
    email = _unique_email()
    created_emails.append(email)
    password = "StrongPassword123!"

    client.post("/api/v1/auth/register", json={"email": email, "password": password})
    pair1 = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    ).json()

    # Rotate refresh token once -> succeeds
    pair2_res = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": pair1["refresh_token"]},
    )
    assert pair2_res.status_code == 200
    pair2 = pair2_res.json()
    assert pair2["refresh_token"] != pair1["refresh_token"]

    # Replaying old pair1 refresh token fails AND revokes pair2
    replay_res = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": pair1["refresh_token"]},
    )
    assert replay_res.status_code == 401

    after_replay = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": pair2["refresh_token"]},
    )
    assert after_replay.status_code == 401


def test_logout_revokes_refresh_token(created_emails):
    client = TestClient(app)
    email = _unique_email()
    created_emails.append(email)
    password = "StrongPassword123!"

    client.post("/api/v1/auth/register", json={"email": email, "password": password})
    tokens = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    ).json()

    logout_res = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert logout_res.status_code == 200
    assert logout_res.json()["message"] == "Successfully logged out"

    # Refreshing with the logged-out token must now fail
    refresh_res = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refresh_res.status_code == 401
