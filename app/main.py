import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx
from app.db.session import engine

configure_logging(settings.LOG_LEVEL)
logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {"name": "System", "description": "Service and database health checks."},
    {"name": "Authentication", "description": "User registration, JWT login, refresh rotation, and logout."},
    {"name": "Users", "description": "Authenticated user profiles and admin RBAC role management."},
    {"name": "Documents", "description": "PDF upload, async extraction status, full-text search, and CRUD."},
    {"name": "API Keys", "description": "Create, list, and revoke scoped API keys for external clients."},
    {"name": "External Integrations", "description": "Machine-to-machine endpoints secured via X-API-Key."},
]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Prepare local storage directory on startup and dispose DB pool on shutdown."""
    settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    yield
    engine.dispose()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    application = FastAPI(
        title=settings.APP_NAME,
        description=(
            "Modular FastAPI & PostgreSQL Document Management and Processing System "
            "supporting JWT authentication, RBAC, async PDF text extraction, "
            "PostgreSQL full-text search, and scoped X-API-Key integrations."
        ),
        debug=settings.DEBUG,
        version="0.1.0",
        openapi_tags=OPENAPI_TAGS,
        swagger_ui_parameters={"persistAuthorization": True},
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

    @application.middleware("http")
    async def request_context_and_security_headers(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        start_time = time.perf_counter()

        try:
            response = await call_next(request)
        finally:
            duration_ms = (time.perf_counter() - start_time) * 1000
            logger.info(
                "HTTP %s %s completed in %.2fms",
                request.method,
                request.url.path,
                duration_ms,
            )
            request_id_ctx.reset(token)

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    register_exception_handlers(application)
    application.include_router(api_router, prefix=settings.API_V1_PREFIX)
    return application


app = create_app()
