from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import DBSession
from app.core.config import settings
from app.schemas.common import HealthResponse

router = APIRouter(tags=["System"])


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Health check",
)
def health_check(db: DBSession) -> HealthResponse | JSONResponse:
    """Verify API availability and PostgreSQL database connectivity."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        payload = HealthResponse(
            status="unhealthy",
            database="unreachable",
            app_name=settings.APP_NAME,
            environment=settings.APP_ENV,
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )

    return HealthResponse(
        status="healthy",
        database="connected",
        app_name=settings.APP_NAME,
        environment=settings.APP_ENV,
    )
