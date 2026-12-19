"""Shared helpers of the BE-07 real detection tests (not a test module).

Everything here talks to the isolated agriguard-test stack only (settings from
``.env.test`` through ``tests.support.real_settings``).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import text

from configs.database import Database
from configs.settings import PROJECT_ROOT, Settings
from src.core.dependencies import get_storage
from src.db.models import metadata
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine
from src.infrastructure.storage.minio_storage import MinioStorage
from src.main import create_app
from tests.integration.test_master_data_api_real import _seed
from tests.support import load_test_env

SAMPLE_DIR = PROJECT_ROOT / "datasets" / "test" / "images"
SEEDED_DAYS_AGO = 20


def sample_files() -> list[Path]:
    files = sorted(p for p in SAMPLE_DIR.iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
    assert len(files) == 10, "datasets/test/images must hold the 10 owner-provided images"
    return files


def synthetic_jpeg(seed: int, size: tuple[int, int] = (160, 120)) -> bytes:
    """A small unique JPEG for fake-engine tests (never sent to the real model)."""
    buffer = io.BytesIO()
    color = (seed * 37 % 256, seed * 91 % 256, seed * 53 % 256)
    Image.new("RGB", size, color).save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def truncate(settings: Settings) -> None:
    database = Database(settings, application_name="agriguard-pytest-detections")
    try:
        health = await database.check_health()
        if health.status != "up":
            pytest.fail(f"Test PostgreSQL is not available ({health.reason}); start the test stack")
        names = ", ".join(table.name for table in metadata.sorted_tables)
        async with database.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    finally:
        await database.dispose()


async def seed(settings: Settings) -> datetime:
    """Demo master data whose trap sessions started SEEDED_DAYS_AGO days ago."""
    started = datetime.now(UTC).replace(microsecond=0) - timedelta(days=SEEDED_DAYS_AGO)
    await _seed(settings, now=started)
    return started


async def query(settings: Settings, sql: str, **params: Any) -> list[dict[str, Any]]:
    database = Database(settings, application_name="agriguard-pytest-query")
    try:
        async with database.session() as session:
            result = await session.execute(text(sql), params)
            return [dict(row) for row in result.mappings()]
    finally:
        await database.dispose()


async def count(settings: Settings, table: str) -> int:
    rows = await query(settings, f"SELECT count(*) AS n FROM {table}")
    return int(rows[0]["n"])


@contextlib.asynccontextmanager
async def running_app(
    settings: Settings,
    *,
    engine: YoloInferenceEngine | None = None,
    storage: Any = None,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """The real app (lifespan included) behind an in-process ASGI client.

    ``engine`` replaces the lifespan engine (fault injection with a fake detector);
    ``storage`` replaces the storage dependency (fault injection wrapper)."""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        if engine is not None:
            app.state.inference = engine
        if storage is not None:
            app.dependency_overrides[get_storage] = lambda: storage
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def login(client: httpx.AsyncClient, role: str) -> dict[str, str]:
    env = load_test_env()
    response = await client.post(
        "/api/v1/auth/login",
        json={"identifier": role.lower(), "password": env[f"DEMO_{role}_PASSWORD"]},
    )
    assert response.status_code == 200, response.json().get("error")
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


async def station_ids(client: httpx.AsyncClient, headers: dict[str, str]) -> list[str]:
    response = await client.get("/api/v1/stations", headers=headers)
    assert response.status_code == 200
    items = sorted(response.json(), key=lambda item: item["station"]["code"])
    return [item["station"]["id"] for item in items]


async def analyze_bytes(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    station_id: str,
    data: bytes,
    *,
    captured_at: datetime | None = None,
    file_name: str = "trap.jpg",
) -> httpx.Response:
    form = {"stationId": station_id}
    if captured_at is not None:
        form["capturedAt"] = captured_at.isoformat()
    return await client.post(
        "/api/v1/detections/analyze",
        headers=headers,
        data=form,
        files={"file": (file_name, data, "image/jpeg")},
    )


def path_of(url: str) -> str:
    """Signed URLs are absolute (PUBLIC_BASE_URL); the ASGI client needs the path."""
    return urlsplit(url).path


def error_code(response: httpx.Response) -> str:
    code: str = response.json()["error"]["code"]
    return code


def confirm_payload(
    analyzed: dict[str, Any],
    verification: str,
    *,
    adjust: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    detection = analyzed["detection"]
    boxes: list[dict[str, Any]] = [dict(box) for box in detection["boxes"]]
    if adjust is not None:
        boxes = adjust(boxes)
    return {
        "imageId": analyzed["image"]["id"],
        "detectionId": detection["id"],
        "boxes": boxes,
        "verification": verification,
        "note": "",
    }


async def object_exists(storage: MinioStorage, bucket: str, key: str) -> bool:
    return await storage.object_exists(bucket, key)
