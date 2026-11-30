from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.deps import get_db
from app.main import app


class _HealthyDB:
    def execute(self, _query):
        return 1


class _UnhealthyDB:
    def execute(self, _query):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))


def test_health_check_returns_200_when_db_connected():
    def _override_db():
        yield _HealthyDB()

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "healthy"
        assert body["database"] == "connected"
    finally:
        app.dependency_overrides.clear()


def test_health_check_returns_503_when_db_unreachable():
    def _override_db():
        yield _UnhealthyDB()

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        response = client.get("/api/v1/health")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "unhealthy"
        assert body["database"] == "unreachable"
    finally:
        app.dependency_overrides.clear()
