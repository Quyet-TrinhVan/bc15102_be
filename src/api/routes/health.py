"""Liveness and readiness probes (outside ``/api/v1``)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Response, status

from src.core.dependencies import DatabaseDep, InferenceDep, SettingsDep, StorageDep
from src.core.schemas import ApiSchema
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine

router = APIRouter(prefix="/health", tags=["health"])


class LivenessResponse(ApiSchema):
    status: Literal["alive"] = "alive"


class DependencyCheck(ApiSchema):
    status: Literal["up", "down", "disabled"]
    latency_ms: float | None = None
    reason: str | None = None


class StorageCheck(DependencyCheck):
    """Bucket counts only: names and endpoints are not exposed on this public probe."""

    buckets_required: int
    buckets_available: int


class ReadinessChecks(ApiSchema):
    database: DependencyCheck
    storage: StorageCheck
    ai: DependencyCheck


class ReadinessResponse(ApiSchema):
    status: Literal["ready", "not_ready"]
    checks: ReadinessChecks
    timestamp: datetime


def _ai_check(enabled: bool, engine: YoloInferenceEngine | None) -> DependencyCheck:
    if not enabled:
        return DependencyCheck(status="disabled", reason="ai_disabled")
    if engine is None:
        return DependencyCheck(status="down", reason="not_initialized")
    health = engine.check_health()
    if health.ready:
        return DependencyCheck(status="up")
    return DependencyCheck(status="down", reason=(health.reason or health.state.value).lower())


@router.get("/live", response_model=LivenessResponse, summary="Liveness probe")
async def live() -> LivenessResponse:
    """The process is running. Does not touch any dependency."""
    return LivenessResponse()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    responses={503: {"model": ReadinessResponse, "description": "A dependency is down"}},
)
async def ready(
    response: Response,
    settings: SettingsDep,
    database: DatabaseDep,
    storage: StorageDep,
    engine: InferenceDep,
) -> ReadinessResponse:
    """PostgreSQL (``SELECT 1``) and MinIO (every required bucket), each with its own
    timeout, and the AI engine when ``AI_ENABLED=true`` (must be loaded: READY).
    With AI disabled it is reported as ``disabled`` and does not affect readiness.
    Reasons are stable codes (no model path, credentials or stack traces)."""
    db_health, storage_health = await asyncio.gather(
        database.check_health(), storage.check_health()
    )
    checks = ReadinessChecks(
        database=DependencyCheck(
            status=db_health.status, latency_ms=db_health.latency_ms, reason=db_health.reason
        ),
        storage=StorageCheck(
            status=storage_health.status,
            latency_ms=storage_health.latency_ms,
            reason=storage_health.reason,
            buckets_required=len(storage.required_buckets),
            buckets_available=sum(storage_health.buckets.values()),
        ),
        ai=_ai_check(settings.AI_ENABLED, engine),
    )
    is_ready = (
        db_health.status == "up" and storage_health.status == "up" and checks.ai.status != "down"
    )
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        response.headers["Retry-After"] = "5"
    return ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        checks=checks,
        timestamp=datetime.now(UTC),
    )
