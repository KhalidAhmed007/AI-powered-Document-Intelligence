"""
app/main.py
-----------
FastAPI application factory.

Design decisions:
- The app is created inside `create_application()` rather than at module
  level.  This makes it trivial to create isolated test instances without
  side effects from CORS, middleware, or DB initialisation.
- The lifespan context manager (preferred over @app.on_event which is
  deprecated) handles startup and shutdown logic.
- A global exception handler converts unhandled exceptions into structured
  JSON responses rather than leaking stack traces to clients.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import router as api_router
from app.core.config import settings
from app.core.logging import configure_logging
from app.db.init_db import init_db

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifespan handler (startup + shutdown)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """
    Runs once on startup (before the `yield`) and once on shutdown (after).

    Startup responsibilities:
    1. Configure structured logging.
    2. Ensure upload/output directories exist.
    3. Initialise the database schema (dev/test only — use Alembic in prod).

    Shutdown responsibilities:
    - Nothing currently; reserved for graceful resource cleanup.
    """
    # ---- Startup ----
    configure_logging(debug=settings.DEBUG)
    settings.ensure_directories()
    init_db()
    logger.info(
        "Application '%s' v%s started (debug=%s)",
        settings.PROJECT_NAME,
        settings.VERSION,
        settings.DEBUG,
    )

    yield  # Application runs here

    # ---- Shutdown ----
    logger.info("Application shutting down.")


# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------

async def _validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """
    Convert Pydantic v2 validation errors into the project's standard
    ErrorResponse shape instead of FastAPI's default response.
    """
    errors = [
        {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": "Request validation failed.", "errors": errors},
    )


async def _unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """
    Catch-all handler for unexpected server errors.

    Logs the full traceback internally but returns a safe, generic message
    to the client — never leaking implementation details.
    """
    logger.exception(
        "Unhandled exception on %s %s", request.method, request.url.path
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "An unexpected error occurred. Please try again later.",
            "errors": None,
        },
    )


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------

def create_application() -> FastAPI:
    """
    Construct and configure the FastAPI application instance.

    Separating construction from the module-level `app` variable makes it
    easy to create a fresh, unconfigured instance in tests via::

        from app.main import create_application
        test_app = create_application()
    """
    application = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        description=settings.DESCRIPTION,
        # Only expose the OpenAPI schema at the versioned URL.
        openapi_url=f"{settings.API_V1_STR}/openapi.json",
        docs_url=f"{settings.API_V1_STR}/docs",
        redoc_url=f"{settings.API_V1_STR}/redoc",
        lifespan=lifespan,
    )

    # ------------------------------------------------------------------
    # Middleware (order matters — first added is outermost)
    # ------------------------------------------------------------------
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Exception handlers
    # ------------------------------------------------------------------
    application.add_exception_handler(
        RequestValidationError, _validation_exception_handler  # type: ignore[arg-type]
    )
    application.add_exception_handler(
        Exception, _unhandled_exception_handler  # type: ignore[arg-type]
    )

    # ------------------------------------------------------------------
    # Routers
    # ------------------------------------------------------------------
    application.include_router(api_router, prefix=settings.API_V1_STR)

    # ------------------------------------------------------------------
    # Root health-check (outside versioned prefix for load-balancer pings)
    # ------------------------------------------------------------------
    @application.get("/health", tags=["Health"], include_in_schema=False)
    async def health_check() -> dict:
        return {
            "status": "ok",
            "project": settings.PROJECT_NAME,
            "version": settings.VERSION,
        }

    return application


# ---------------------------------------------------------------------------
# Module-level app instance — used by uvicorn:
#   uvicorn app.main:app --reload
# ---------------------------------------------------------------------------
app: FastAPI = create_application()
