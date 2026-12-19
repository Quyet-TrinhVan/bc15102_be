"""Public service information (no hosts, credentials or internal details)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from src.core.dependencies import SettingsDep
from src.core.schemas import ApiSchema

router = APIRouter(tags=["info"])


class FeatureStatus(ApiSchema):
    authentication: Literal["disabled", "demo"]
    ai_detection: Literal["disabled"]


class InfoResponse(ApiSchema):
    name: str
    version: str
    environment: str
    api_version: Literal["v1"] = "v1"
    timezone: str
    server_time: datetime
    features: FeatureStatus


@router.get("/info", response_model=InfoResponse, summary="Service information")
async def info(settings: SettingsDep) -> InfoResponse:
    return InfoResponse(
        name=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        timezone=settings.TIMEZONE,
        server_time=datetime.now(UTC).astimezone(ZoneInfo(settings.TIMEZONE)),
        features=FeatureStatus(
            authentication="demo" if settings.DEMO_AUTH_ENABLED else "disabled",
            ai_detection="disabled",
        ),
    )
