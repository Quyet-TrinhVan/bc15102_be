"""FastAPI dependencies for shared resources created by the lifespan."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from configs.database import Database
from configs.settings import Settings
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine
from src.infrastructure.storage.minio_storage import MinioStorage


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def get_storage(request: Request) -> MinioStorage:
    storage: MinioStorage = request.app.state.storage
    return storage


def get_inference_engine(request: Request) -> YoloInferenceEngine | None:
    """The engine created by the lifespan when AI_ENABLED=true, else ``None``."""
    engine: YoloInferenceEngine | None = getattr(request.app.state, "inference", None)
    return engine


async def get_db_session(
    database: Annotated[Database, Depends(get_database)],
) -> AsyncGenerator[AsyncSession, None]:
    """One session per request. Never commits: services own transactions."""
    async with database.session() as session:
        yield session


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DatabaseDep = Annotated[Database, Depends(get_database)]
StorageDep = Annotated[MinioStorage, Depends(get_storage)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
InferenceDep = Annotated[YoloInferenceEngine | None, Depends(get_inference_engine)]
