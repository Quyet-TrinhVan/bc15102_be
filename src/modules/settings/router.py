"""Settings endpoints (SET-01..04). Only ADMIN changes global settings (BE-08 D02):
thresholds and notification options need ``settings:thresholds`` (the options
include the minimum alert level), the default schedule ``settings:schedule``.
Station schedules stay on ``PUT /stations/{id}/configuration`` (``station:write``).
``/settings/storage`` and demo reset are REMOVED_FROM_DEMO."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from configs.responses import error_responses
from src.core.dependencies import DbSessionDep, SettingsDep
from src.core.security import CurrentUser, CurrentUserDep, Permission, require_permission
from src.modules.settings.schemas import (
    AppSettingsResponse,
    MonitoringScheduleSchema,
    NotificationSettingsSchema,
    ThresholdsUpdateRequest,
)
from src.modules.settings.service import SettingsService

router = APIRouter(tags=["settings"])

ThresholdAdmin = Annotated[CurrentUser, Depends(require_permission(Permission.SETTINGS_THRESHOLDS))]
ScheduleAdmin = Annotated[CurrentUser, Depends(require_permission(Permission.SETTINGS_SCHEDULE))]


def get_settings_service(session: DbSessionDep, settings: SettingsDep) -> SettingsService:
    return SettingsService(
        session, demo_historical_observations=settings.DEMO_HISTORICAL_OBSERVATIONS_ENABLED
    )


ServiceDep = Annotated[SettingsService, Depends(get_settings_service)]


@router.get(
    "/settings",
    response_model=AppSettingsResponse,
    summary="Cài đặt hệ thống (ngưỡng, thông báo, lịch mặc định)",
    responses=error_responses(401, 503),
)
async def get_app_settings(_user: CurrentUserDep, service: ServiceDep) -> AppSettingsResponse:
    return await service.get()


@router.put(
    "/settings/thresholds",
    response_model=AppSettingsResponse,
    summary="Cập nhật đủ 4 ngưỡng cảnh báo (ADMIN)",
    responses=error_responses(401, 403, 422, 503),
)
async def update_thresholds(
    user: ThresholdAdmin, payload: ThresholdsUpdateRequest, service: ServiceDep
) -> AppSettingsResponse:
    return await service.update_thresholds(user, payload)


@router.put(
    "/settings/notifications",
    response_model=AppSettingsResponse,
    summary="Cập nhật tùy chọn thông báo (ADMIN)",
    responses=error_responses(401, 403, 422, 503),
)
async def update_notifications(
    user: ThresholdAdmin, payload: NotificationSettingsSchema, service: ServiceDep
) -> AppSettingsResponse:
    return await service.update_notifications(user, payload)


@router.put(
    "/settings/schedule",
    response_model=AppSettingsResponse,
    summary="Cập nhật lịch giám sát mặc định (ADMIN)",
    responses=error_responses(401, 403, 422, 503),
)
async def update_schedule(
    user: ScheduleAdmin, payload: MonitoringScheduleSchema, service: ServiceDep
) -> AppSettingsResponse:
    return await service.update_schedule(user, payload)
