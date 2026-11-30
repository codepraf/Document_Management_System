from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.exceptions import (
    AuthenticationError,
    InvalidFileError,
    NotFoundError,
    PermissionDeniedError,
    register_exception_handlers,
)


class _DummyBody(BaseModel):
    count: int


def _build_test_app() -> FastAPI:
    test_app = FastAPI()

    @test_app.middleware("http")
    async def inject_request_id(request, call_next):
        request.state.request_id = request.headers.get("X-Request-ID") or "req-test-123"
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    register_exception_handlers(test_app)

    @test_app.get("/not-found")
    def raise_not_found():
        raise NotFoundError("Document missing")

    @test_app.get("/forbidden")
    def raise_forbidden():
        raise PermissionDeniedError("Not your document")

    @test_app.get("/unauth")
    def raise_unauth():
        raise AuthenticationError("Bad token")

    @test_app.get("/bad-file")
    def raise_bad_file():
        raise InvalidFileError("Not a PDF")

    @test_app.post("/validate")
    def validate_body(body: _DummyBody):
        return body

    @test_app.get("/boom")
    def raise_unhandled():
        raise RuntimeError("sensitive internal db connection string leaked")

    return test_app


def test_domain_exceptions_return_uniform_error_payload():
    client = TestClient(_build_test_app(), raise_server_exceptions=False)

    res = client.get("/not-found", headers={"X-Request-ID": "trace-404"})
    assert res.status_code == 404
    assert res.headers["X-Request-ID"] == "trace-404"
    assert res.json() == {
        "status_code": 404,
        "error_code": "NOT_FOUND",
        "message": "Document missing",
        "request_id": "trace-404",
        "details": None,
    }

    assert client.get("/forbidden").status_code == 403
    assert client.get("/unauth").status_code == 401
    assert client.get("/bad-file").status_code == 400


def test_validation_error_returns_structured_fields():
    client = TestClient(_build_test_app(), raise_server_exceptions=False)
    res = client.post("/validate", json={"count": "not-an-int"})
    assert res.status_code == 422
    body = res.json()
    assert body["error_code"] == "VALIDATION_ERROR"
    assert body["request_id"] == "req-test-123"
    assert body["details"][0]["field"] == "body.count"


def test_unhandled_exception_suppresses_internal_traceback():
    client = TestClient(_build_test_app(), raise_server_exceptions=False)
    res = client.get("/boom")
    assert res.status_code == 500
    body = res.json()
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert "sensitive" not in body["message"]
    assert body["request_id"] == "req-test-123"
