"""Application lifespan: create and close shared resources.

Startup creates the database engine and storage client (no schema changes, no
migrations) and, when ``AI_ENABLED=true``, loads the YOLO checkpoint once
(SHA-256 verified, restricted loading; BE-04 engine). It then logs one readiness
snapshot. The app starts even if PostgreSQL, MinIO or the model is unavailable:
``/health/ready`` reports it as 503 and detection answers 503. Shutdown closes the
inference engine (queued work cancelled, running inference awaited) first.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from loguru import logger

from configs.database import Database
from configs.settings import Settings
from src.infrastructure.inference.exceptions import InferenceError
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine
from src.infrastructure.storage.minio_storage import MinioStorage


async def _start_inference(settings: Settings) -> YoloInferenceEngine | None:
    if not settings.AI_ENABLED:
        return None
    engine = YoloInferenceEngine(settings)
    try:
        await engine.initialize()
    except InferenceError as exc:
        # Logged by the engine; readiness stays 503 and analyze answers 503.
        logger.error("AI enabled but the model is not ready ({})", exc.error_code.value)
    return engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    database = Database(settings)
    storage = MinioStorage(settings)
    app.state.database = database
    app.state.storage = storage
    logger.info(
        "Starting {} {} (env={}, ai={})",
        settings.APP_NAME,
        settings.APP_VERSION,
        settings.APP_ENV,
        "enabled" if settings.AI_ENABLED else "disabled",
    )
    engine = await _start_inference(settings)
    app.state.inference = engine
    db_health, storage_health = await asyncio.gather(
        database.check_health(), storage.check_health()
    )
    if db_health.status == "up" and storage_health.status == "up":
        logger.info("Dependencies ready: database and storage are up")
    else:
        logger.warning(
            "Dependencies not ready: database={} ({}) storage={} ({})",
            db_health.status,
            db_health.reason,
            storage_health.status,
            storage_health.reason,
        )
    try:
        yield
    finally:
        if engine is not None:
            await engine.close()
        storage.close()
        await database.dispose()
        logger.info("Shutdown complete")
        await logger.complete()
