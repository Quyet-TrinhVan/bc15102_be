"""Monitoring endpoints (MON-01..06). Read-only; every endpoint needs a login."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from configs.responses import error_responses
from src.core.dependencies import DbSessionDep
from src.core.ids import EntityId
from src.core.security import CurrentUserDep
from src.db.models.enums import RiskLevel, VerificationStatus
from src.modules.images.dependencies import ImageUrlDep
from src.modules.monitoring.schemas import (
    ActivityResponse,
    DashboardMetricsResponse,
    MonitoringRowResponse,
    MonitoringStatsResponse,
    PlotComparisonResponse,
    TrendDataResponse,
)
from src.modules.monitoring.service import (
    Granularity,
    MonitoringFilter,
    MonitoringService,
    TrendMetric,
)

router = APIRouter(tags=["monitoring"])


def get_monitoring_service(session: DbSessionDep, images: ImageUrlDep) -> MonitoringService:
    return MonitoringService(session, images)


ServiceDep = Annotated[MonitoringService, Depends(get_monitoring_service)]


def monitoring_filter(
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    plot_id: Annotated[EntityId | None, Query(alias="plotId")] = None,
    station_id: Annotated[EntityId | None, Query(alias="stationId")] = None,
    trap_session_id: Annotated[EntityId | None, Query(alias="trapSessionId")] = None,
    verification: Annotated[VerificationStatus | Literal["ALL"] | None, Query()] = None,
    risk_level: Annotated[RiskLevel | Literal["ALL"] | None, Query(alias="riskLevel")] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> MonitoringFilter:
    """Frontend ``MonitoringFilter`` (``ALL`` = no filter; dates are local, inclusive)."""
    return MonitoringFilter(
        farm_id=farm_id,
        plot_id=plot_id,
        station_id=station_id,
        trap_session_id=trap_session_id,
        verification=None if verification in (None, "ALL") else VerificationStatus(verification),
        risk_level=None if risk_level in (None, "ALL") else RiskLevel(risk_level),
        date_from=date_from,
        date_to=date_to,
    )


FilterDep = Annotated[MonitoringFilter, Depends(monitoring_filter)]


@router.get(
    "/monitoring/summary",
    response_model=DashboardMetricsResponse,
    summary="Chỉ số tổng quan (dashboard)",
    responses=error_responses(401, 422, 503),
)
async def summary(
    _user: CurrentUserDep,
    service: ServiceDep,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
) -> DashboardMetricsResponse:
    return await service.summary(farm_id)


@router.get(
    "/monitoring/trend",
    response_model=TrendDataResponse,
    summary="Xu hướng số rầy theo trạm (ngày/tuần/tháng, lịch Asia/Ho_Chi_Minh)",
    responses=error_responses(401, 422, 503),
)
async def trend(
    _user: CurrentUserDep,
    service: ServiceDep,
    granularity: Annotated[Granularity, Query()] = "day",
    metric: Annotated[TrendMetric, Query()] = "trap",
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    plot_id: Annotated[EntityId | None, Query(alias="plotId")] = None,
    station_ids: Annotated[list[EntityId] | None, Query(alias="stationIds")] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> TrendDataResponse:
    return await service.trend(
        MonitoringFilter(farm_id=farm_id, plot_id=plot_id, date_from=date_from, date_to=date_to),
        granularity=granularity,
        metric=metric,
        station_ids=station_ids,
    )


@router.get(
    "/monitoring/records",
    response_model=list[MonitoringRowResponse],
    summary="Lịch sử quan sát đã xác minh (mới nhất trước)",
    responses=error_responses(401, 422, 503),
)
async def records(
    _user: CurrentUserDep, service: ServiceDep, flt: FilterDep
) -> list[MonitoringRowResponse]:
    return await service.records(flt)


@router.get(
    "/monitoring/stats",
    response_model=MonitoringStatsResponse,
    summary="Thống kê theo phiên bẫy",
    responses=error_responses(401, 422, 503),
)
async def stats(
    _user: CurrentUserDep, service: ServiceDep, flt: FilterDep
) -> MonitoringStatsResponse:
    return await service.stats(flt)


@router.get(
    "/monitoring/plots",
    response_model=list[PlotComparisonResponse],
    summary="So sánh theo lô",
    responses=error_responses(401, 422, 503),
)
async def plots(
    _user: CurrentUserDep, service: ServiceDep, flt: FilterDep
) -> list[PlotComparisonResponse]:
    return await service.plots(flt)


@router.get(
    "/activities",
    response_model=list[ActivityResponse],
    tags=["activities"],
    summary="Hoạt động gần đây (mới nhất trước)",
    responses=error_responses(401, 422, 503),
)
async def activities(
    _user: CurrentUserDep,
    service: ServiceDep,
    farm_id: Annotated[EntityId | None, Query(alias="farmId")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ActivityResponse]:
    return await service.activities(farm_id, limit)
