"""FastAPI application factory.

Entrypoint for uvicorn: ``src.main:app`` (created lazily on first access, so
importing this module reads no settings and opens no connection)::

    uv run uvicorn src.main:app --host 127.0.0.1 --port 8000

Tests call ``create_app(settings)`` with their own ``Settings``.
"""

from __future__ import annotations

from functools import cache

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from configs.exceptions_handler import register_exception_handlers
from configs.logging_settings import setup_logging
from configs.settings import Settings, get_settings
from src.api.router import build_api_router
from src.core.lifespan import lifespan
from src.core.middleware.request_id import REQUEST_ID_HEADER, RequestIDMiddleware
from src.modules.auth.service import DemoAuthService
from src.modules.images.service import ImageUrlService


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings)

    app = FastAPI(
        title=f"{settings.APP_NAME} API",
        version=settings.APP_VERSION,
        description="AgriGuard AI backend: citrus psyllid monitoring.",
        # Never True: FastAPI debug mode returns tracebacks to clients.
        debug=False,
        lifespan=lifespan,
        # Documentation follows API_DOCS_ENABLED (default: off in production).
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.settings = settings
    # Demo sessions live in this application instance (one worker; ADR-028).
    app.state.authenticator = DemoAuthService(settings)
    # Signs short-lived image URLs (OD-10); no I/O.
    app.state.image_urls = ImageUrlService(settings)

    # Middleware order (outermost first): RequestID -> CORS -> UnhandledException.
    register_exception_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ALLOWED_ORIGINS,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=settings.CORS_ALLOWED_METHODS,
        allow_headers=settings.CORS_ALLOWED_HEADERS,
        # Content-Disposition: the browser reads the report file name (RPT-06, BE-10A FIX-02).
        expose_headers=[REQUEST_ID_HEADER, "Content-Disposition"],
        max_age=600,
    )
    app.add_middleware(RequestIDMiddleware)

    app.include_router(build_api_router(settings))
    return app


@cache
def _default_app() -> FastAPI:
    return create_app()


def __getattr__(name: str) -> FastAPI:
    if name == "app":
        return _default_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
