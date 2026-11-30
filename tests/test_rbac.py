import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.api.deps import require_roles
from app.core.exceptions import PermissionDeniedError
from app.db.session import SessionLocal
from app.main import app
from app.models.user import User, UserRole
from app.services.document_service import DocumentService


@pytest.fixture()
def tracked_emails():
    """Track test users created in PostgreSQL and clean them up after each test."""
    emails: list[str] = []
    yield emails
    if emails:
        with SessionLocal() as db:
            db.execute(delete(User).where(User.email.in_(emails)))
            db.commit()


def _create_and_login(
    client: TestClient,
    tracked_emails: list[str],
    *,
    role: UserRole = UserRole.USER,
) -> tuple[str, str, str]:
    email = f"rbac_{uuid.uuid4().hex[:10]}@example.com"
    password = "StrongPassword123!"
    tracked_emails.append(email)

    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": role.value.title()},
    )
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    if role != UserRole.USER:
        with SessionLocal() as db:
            user = db.get(User, uuid.UUID(user_id))
            assert user is not None
            user.role = role
            db.commit()

    tokens = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    ).json()
    return user_id, email, tokens["access_token"]


def test_users_me_requires_auth_and_returns_profile(tracked_emails):
    client = TestClient(app)
    assert client.get("/api/v1/users/me").status_code == 401

    user_id, email, token = _create_and_login(client, tracked_emails, role=UserRole.VIEWER)
    res = client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    body = res.json()
    assert body["id"] == user_id
    assert body["email"] == email
    assert body["role"] == "viewer"
    assert "hashed_password" not in body


def test_admin_only_user_listing_and_role_updates(tracked_emails):
    client = TestClient(app)
    _, _, user_token = _create_and_login(client, tracked_emails, role=UserRole.USER)
    _, _, viewer_token = _create_and_login(client, tracked_emails, role=UserRole.VIEWER)
    admin_id, _, admin_token = _create_and_login(client, tracked_emails, role=UserRole.ADMIN)
    target_id, _, _ = _create_and_login(client, tracked_emails, role=UserRole.USER)

    # Non-admins cannot list users or update roles
    assert client.get(
        "/api/v1/users", headers={"Authorization": f"Bearer {user_token}"}
    ).status_code == 403
    assert client.get(
        "/api/v1/users", headers={"Authorization": f"Bearer {viewer_token}"}
    ).status_code == 403
    assert (
        client.patch(
            f"/api/v1/users/{target_id}/role",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"role": "admin"},
        ).status_code
        == 403
    )

    # Admin can list users with pagination
    list_res = client.get(
        "/api/v1/users?page=1&page_size=5",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert list_res.status_code == 200
    list_body = list_res.json()
    assert list_body["page"] == 1
    assert list_body["page_size"] == 5
    assert list_body["total"] >= 4
    assert len(list_body["items"]) <= 5

    # Admin can update target user's role
    patch_res = client.patch(
        f"/api/v1/users/{target_id}/role",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"role": "viewer"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["role"] == "viewer"

    # Admin self-demotion is blocked
    self_demote = client.patch(
        f"/api/v1/users/{admin_id}/role",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"role": "user"},
    )
    assert self_demote.status_code == 422

    # Missing target user returns 404
    missing_res = client.patch(
        f"/api/v1/users/{uuid.uuid4()}/role",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"role": "viewer"},
    )
    assert missing_res.status_code == 404


def test_require_roles_dependency_factory():
    checker = require_roles(UserRole.USER, UserRole.ADMIN)
    viewer = SimpleNamespace(id=uuid.uuid4(), role=UserRole.VIEWER)
    regular = SimpleNamespace(id=uuid.uuid4(), role=UserRole.USER)
    admin = SimpleNamespace(id=uuid.uuid4(), role=UserRole.ADMIN)

    assert checker(regular) is regular
    assert checker(admin) is admin
    with pytest.raises(PermissionDeniedError):
        checker(viewer)


def test_document_service_ownership_and_role_enforcement():
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()

    owner_user = SimpleNamespace(id=owner_id, role=UserRole.USER)
    other_user = SimpleNamespace(id=other_id, role=UserRole.USER)
    viewer_owner = SimpleNamespace(id=owner_id, role=UserRole.VIEWER)
    admin_user = SimpleNamespace(id=other_id, role=UserRole.ADMIN)

    doc = SimpleNamespace(id=uuid.uuid4(), owner_id=owner_id)

    # Upload checks
    DocumentService.ensure_can_upload(owner_user)
    DocumentService.ensure_can_upload(admin_user)
    with pytest.raises(PermissionDeniedError):
        DocumentService.ensure_can_upload(viewer_owner)

    # Read checks: owner and admin allowed, unrelated user blocked
    assert DocumentService.authorize_document_read(doc, owner_user) is doc
    assert DocumentService.authorize_document_read(doc, admin_user) is doc
    assert DocumentService.authorize_document_read(doc, viewer_owner) is doc
    with pytest.raises(PermissionDeniedError):
        DocumentService.authorize_document_read(doc, other_user)

    # Write checks: owner (user) and admin allowed, unrelated user and viewer blocked
    assert DocumentService.authorize_document_write(doc, owner_user) is doc
    assert DocumentService.authorize_document_write(doc, admin_user) is doc
    with pytest.raises(PermissionDeniedError):
        DocumentService.authorize_document_write(doc, other_user)
    with pytest.raises(PermissionDeniedError):
        DocumentService.authorize_document_write(doc, viewer_owner)
