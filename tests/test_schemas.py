import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.models.document import DocumentStatus
from app.models.user import UserRole
from app.schemas.api_key import ApiKeyCreatedResponse, ApiKeyResponse
from app.schemas.auth import RegisterRequest
from app.schemas.document import DocumentDetailResponse, DocumentSummaryResponse
from app.schemas.user import UserResponse


def test_register_request_forbids_extra_fields_like_role():
    with pytest.raises(ValidationError):
        RegisterRequest(
            email="alice@example.com",
            password="strongpassword123",
            role="admin",
        )


def test_user_response_excludes_hashed_password():
    assert "hashed_password" not in UserResponse.model_fields
    user = UserResponse(
        id=uuid.uuid4(),
        email="alice@example.com",
        full_name="Alice",
        role=UserRole.USER,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    assert "hashed_password" not in user.model_dump()


def test_document_schemas_exclude_stored_path_and_project_list_fields():
    assert "stored_path" not in DocumentSummaryResponse.model_fields
    assert "extracted_text" not in DocumentSummaryResponse.model_fields
    assert "stored_path" not in DocumentDetailResponse.model_fields
    assert "extracted_text" in DocumentDetailResponse.model_fields

    summary = DocumentSummaryResponse(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        title="Spec",
        description=None,
        original_filename="spec.pdf",
        content_type="application/pdf",
        file_size_bytes=1024,
        status=DocumentStatus.PENDING,
        page_count=None,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    assert summary.status == DocumentStatus.PENDING


def test_api_key_schemas_exclude_key_hash_and_secret_from_listing():
    assert "key_hash" not in ApiKeyResponse.model_fields
    assert "secret_key" not in ApiKeyResponse.model_fields
    assert "secret_key" in ApiKeyCreatedResponse.model_fields
