"""Monitoring computations from persisted detections (BE-07, D07).

Definitions (docs/api/DETECTION_WORKFLOW.md §8):

- observation: a detection VERIFIED or ADJUSTED by a person. PENDING drafts and
  REJECTED photos are never observations (PENDING drafts are counted apart in
  ``pendingRecords``).
- trap count: verified count of one observation (pests on the trap at capture time).
- new count: trap count minus the previous observation's trap count in the same
  trap session, ordered by (captured_at, image id); first observation = its trap
  count (baseline); a decrease = unknown (``null``). An estimate, not tracking.
- current count of a station: trap count of the latest observation of its ACTIVE
  trap session; a station without one has *no data* (not zero).
- risk level: highest configured threshold reached (``alert_thresholds``, values
  DEMO_DEFAULT until an agronomist approves them); nothing is hard-coded.

Calendar dates (filters, trend periods) are Asia/Ho_Chi_Minh; timestamps stay UTC.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import ErrorCode
from src.core.ids import to_api_id
from src.db.models import Station, TrapSession
from src.db.models.enums import RiskLevel, VerificationStatus
from src.modules.common import (
    DEMO_DEFAULT_MARKER,
    LOCAL_TZ,
    OBSERVATION_STATUSES,
    field_invalid,
    level_for_count,
)
from src.modules.images.service import ImageUrlService
from src.modules.monitoring.repository import (
    MonitoringRepository,
    Observation,
    ObservationScope,
    ThresholdRow,
)
from src.modules.monitoring.schemas import (
    ActivityResponse,
    DashboardMetricsResponse,
    MonitoringRecordResponse,
    MonitoringRowResponse,
    MonitoringStatsResponse,
    PlotComparisonResponse,
    TrapSessionSummaryItem,
    TrendDataResponse,
    TrendSeriesResponse,
    TrendThresholdResponse,
)
from src.modules.stations.schemas import StationDetailResponse, TrapSessionResponse
from src.utils.clock import Clock, utc_now

Granularity = Literal["day", "week", "month"]
TrendMetric = Literal["trap", "new"]
RECENT_SYNC = timedelta(hours=24)
DEFAULT_TREND_DAYS = 30
MAX_RANGE_DAYS = 731


@dataclass(frozen=True, slots=True)
class MonitoringFilter:
    """Frontend ``MonitoringFilter``; ``from``/``to`` are inclusive local dates."""

    farm_id: int | None = None
    plot_id: int | None = None
    station_id: int | None = None
    trap_session_id: int | None = None
    verification: VerificationStatus | None = None
    risk_level: RiskLevel | None = None
    date_from: date | None = None
    date_to: date | None = None

    def __post_init__(self) -> None:
        # Validate the range before any query (``from > to`` is a 422).
        date_bounds(self.date_from, self.date_to)


def local_day_start(day: date) -> datetime:
    """UTC instant of 00:00 Asia/Ho_Chi_Minh on ``day``."""
    return datetime.combine(day, time(0), LOCAL_TZ)


def date_bounds(
    date_from: date | None, date_to: date | None
) -> tuple[datetime | None, datetime | None]:
    """Inclusive local dates -> ``[start, end)`` instants. ``from > to`` is a 422."""
    if date_from and date_to and date_from > date_to:
        raise field_invalid(
            ErrorCode.VALIDATION_ERROR, "from", "Ngày bắt đầu phải trước ngày kết thúc."
        )
    start = local_day_start(date_from) if date_from else None
    end = local_day_start(date_to + timedelta(days=1)) if date_to else None
    return start, end


def period_key(moment: datetime, granularity: Granularity) -> str:
    day = moment.astimezone(LOCAL_TZ).date()
    return day_period_key(day, granularity)


def day_period_key(day: date, granularity: Granularity) -> str:
    if granularity == "day":
        return day.isoformat()
    if granularity == "week":  # weeks start on Monday, like the frontend
        return (day - timedelta(days=day.weekday())).isoformat()
    return f"{day.year:04d}-{day.month:02d}"


def period_label(key: str, granularity: Granularity) -> str:
    if granularity == "month":
        year, month = key.split("-")
        return f"T{int(month)}/{year}"
    start = date.fromisoformat(key)
    if granularity == "day":
        return f"{start:%d/%m}"
    return f"{start:%d/%m}–{start + timedelta(days=6):%d/%m}"


def enumerate_periods(date_from: date, date_to: date, granularity: Granularity) -> list[str]:
    keys: list[str] = []
    day = date_from
    while day <= date_to:
        key = day_period_key(day, granularity)
        if key not in keys:
            keys.append(key)
        day += timedelta(days=1)
    return keys


def aggregate_by_period(
    observations: Iterable[Observation], granularity: Granularity, metric: TrendMetric
) -> dict[str, dict[int, int]]:
    """``period -> station -> value``. ``trap``: highest trap count in the period
    (repeated photos of one trap are never added up). ``new``: sum of the known
    new counts. Periods without observations are absent (rendered as ``null``)."""
    result: dict[str, dict[int, int]] = defaultdict(dict)
    for item in observations:
        by_station = result[period_key(item.captured_at, granularity)]
        previous = by_station.get(item.station_id)
        if metric == "trap":
            by_station[item.station_id] = (
                item.trap_count if previous is None else max(previous, item.trap_count)
            )
        else:
            by_station[item.station_id] = (previous or 0) + (item.new_count or 0)
    return result


def _levels(thresholds: Sequence[ThresholdRow]) -> list[tuple[RiskLevel, int]]:
    return [(row.level, row.min_count) for row in thresholds]


def to_record(item: Observation, thresholds: Sequence[ThresholdRow]) -> MonitoringRecordResponse:
    return MonitoringRecordResponse(
        id=to_api_id(item.detection_id),
        station_id=to_api_id(item.station_id),
        farm_id=to_api_id(item.farm_id),
        plot_id=to_api_id(item.plot_id),
        trap_session_id=to_api_id(item.trap_session_id),
        image_id=to_api_id(item.image_id),
        detection_id=to_api_id(item.detection_id),
        captured_at=item.captured_at,
        captured_at_source=item.captured_at_source,
        uploaded_at=item.uploaded_at,
        trap_count=item.trap_count,
        new_count=item.new_count,
        risk_level=level_for_count(item.trap_count, _levels(thresholds)),
        verification=item.verification,
        verified_at=item.verified_at,
        created_at=item.created_at,
    )


class MonitoringService:
    def __init__(
        self, session: AsyncSession, images: ImageUrlService, *, clock: Clock = utc_now
    ) -> None:
        self.session = session
        self.repo = MonitoringRepository(session)
        self.images = images
        self._clock = clock

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _scope(flt: MonitoringFilter) -> ObservationScope:
        start, end = date_bounds(flt.date_from, flt.date_to)
        return ObservationScope(
            farm_id=flt.farm_id,
            plot_id=flt.plot_id,
            station_ids=None if flt.station_id is None else [flt.station_id],
            trap_session_id=flt.trap_session_id,
            start=start,
            end=end,
        )

    async def _observations(
        self, flt: MonitoringFilter, thresholds: Sequence[ThresholdRow]
    ) -> list[Observation]:
        if flt.verification is not None and flt.verification not in OBSERVATION_STATUSES:
            return []  # PENDING / REJECTED are never observations
        items = await self.repo.observations(self._scope(flt))
        if flt.verification is not None:
            items = [item for item in items if item.verification == flt.verification]
        if flt.risk_level is not None:
            levels = _levels(thresholds)
            items = [i for i in items if level_for_count(i.trap_count, levels) == flt.risk_level]
        return items

    # ------------------------------------------------------------------ public API
    async def records_for_detections(
        self, detection_ids: Sequence[int]
    ) -> dict[int, MonitoringRecordResponse]:
        """Monitoring record of each given detection that is an observation."""
        async with self.session.begin():
            items = await self.repo.observations(ObservationScope(detection_ids=detection_ids))
            thresholds = await self.repo.thresholds()
        return {item.detection_id: to_record(item, thresholds) for item in items}

    async def current_counts(self, station_ids: Sequence[int]) -> dict[int, int]:
        """Current trap count per station (latest observation of the ACTIVE trap
        session). Stations without one are absent: no data, not zero."""
        async with self.session.begin():
            return await self.repo.latest_counts_in_active_sessions(station_ids)

    async def latest_records(
        self, station_ids: Sequence[int]
    ) -> dict[int, tuple[MonitoringRecordResponse, str, str]]:
        """Latest observation of each station (any trap session; caller's transaction)
        with the bucket/key of its photo. Stations without observation are absent."""
        ids = await self.repo.latest_observation_ids(station_ids)
        if not ids:
            return {}
        items = await self.repo.observations(ObservationScope(detection_ids=list(ids.values())))
        thresholds = await self.repo.thresholds()
        return {
            item.station_id: (to_record(item, thresholds), item.bucket, item.object_key)
            for item in items
        }

    async def summary(self, farm_id: int | None) -> DashboardMetricsResponse:
        async with self.session.begin():
            farms = await self.repo.farms(farm_id)
            plots = await self.repo.plots(farm_id)
            stations = await self.repo.stations(ObservationScope(farm_id=farm_id))
            counts = await self.repo.latest_counts_in_active_sessions([s.id for s in stations])
            open_alerts, new_alerts, with_alert = await self.repo.alert_counts(farm_id)
        now = self._clock()
        return DashboardMetricsResponse(
            region_count=len({farm.region_id for farm in farms}),
            farm_count=len(farms),
            plot_count=len(plots),
            station_count=len(stations),
            synced_recently_count=sum(
                1 for s in stations if s.last_sync_at and now - s.last_sync_at <= RECENT_SYNC
            ),
            latest_total_count=sum(counts.values()),
            stations_with_data=len(counts),
            stations_with_alert=with_alert,
            open_alerts=open_alerts,
            new_alerts=new_alerts,
            generated_at=now,
        )

    async def trend(
        self,
        flt: MonitoringFilter,
        *,
        granularity: Granularity,
        metric: TrendMetric,
        station_ids: Sequence[int] | None,
    ) -> TrendDataResponse:
        today = self._clock().astimezone(LOCAL_TZ).date()
        date_to = flt.date_to or today
        date_from = flt.date_from or date_to - timedelta(days=DEFAULT_TREND_DAYS - 1)
        if (date_to - date_from).days > MAX_RANGE_DAYS:
            raise field_invalid(
                ErrorCode.VALIDATION_ERROR, "from", "Khoảng thời gian tối đa là 2 năm."
            )
        start, end = date_bounds(date_from, date_to)
        scope = ObservationScope(
            farm_id=flt.farm_id,
            plot_id=flt.plot_id,
            station_ids=list(station_ids) if station_ids else None,
            start=start,
            end=end,
        )
        async with self.session.begin():
            stations = await self.repo.stations(scope)
            items = await self.repo.observations(scope)
            thresholds = await self.repo.thresholds()
        aggregated = aggregate_by_period(items, granularity, metric)
        points: list[dict[str, str | int | None]] = []
        for key in enumerate_periods(date_from, date_to, granularity):
            point: dict[str, str | int | None] = {
                "key": key,
                "label": period_label(key, granularity),
            }
            values = aggregated.get(key, {})
            for station in stations:
                point[to_api_id(station.id)] = values.get(station.id)
            points.append(point)
        if metric == "trap":
            note = (
                "Số rầy trên tấm bẫy theo ảnh đã xác minh (lớn nhất trong kỳ, không cộng dồn "
                "các ảnh của cùng một tấm bẫy; về 0 khi thay bẫy). Kỳ không có ảnh: để trống."
            )
        else:
            note = (
                "Số rầy mới ghi nhận (ước lượng) = chênh lệch giữa các ảnh đã xác minh liên "
                "tiếp của cùng phiên bẫy; ảnh đầu phiên tính toàn bộ số đếm. Kỳ không có ảnh: "
                "để trống."
            )
        return TrendDataResponse(
            points=points,
            series=[
                TrendSeriesResponse(id=to_api_id(s.id), code=s.code, name=s.name) for s in stations
            ],
            thresholds=[
                TrendThresholdResponse(level=t.level, min_count=t.min_count, label=t.label)
                for t in thresholds
                if t.level is not RiskLevel.NORMAL
            ],
            thresholds_demo_default=any(DEMO_DEFAULT_MARKER in t.description for t in thresholds),
            note=note,
        )

    async def records(self, flt: MonitoringFilter) -> list[MonitoringRowResponse]:
        async with self.session.begin():
            thresholds = await self.repo.thresholds()
            items = await self._observations(flt, thresholds)
            confidences = await self.repo.avg_confidences([i.detection_id for i in items])
        return [
            MonitoringRowResponse(
                **to_record(item, thresholds).model_dump(),
                station_code=item.station_code,
                station_name=item.station_name,
                plot_name=item.plot_name,
                session_code=item.session_code,
                image_ref=self.images.url_for(item.bucket, item.object_key),
                avg_confidence=round(confidences.get(item.detection_id, 0.0), 4),
            )
            for item in items
        ]

    async def stats(self, flt: MonitoringFilter) -> MonitoringStatsResponse:
        scope = self._scope(flt)
        async with self.session.begin():
            thresholds = await self.repo.thresholds()
            items = await self._observations(flt, thresholds)
            pending = (
                await self.repo.pending_count(scope)
                if flt.verification in (None, VerificationStatus.PENDING)
                else 0
            )
            stations = await self.repo.stations(
                ObservationScope(
                    farm_id=flt.farm_id, plot_id=flt.plot_id, station_ids=scope.station_ids
                )
            )
            current = await self.repo.latest_counts_in_active_sessions([s.id for s in stations])
            session_ids = sorted({item.trap_session_id for item in items})
            sessions = await self.repo.sessions(session_ids)
            whole = await self.repo.session_stats(session_ids)
        peak_in_range: dict[int, int] = {}
        for item in items:
            peak_in_range[item.trap_session_id] = max(
                peak_in_range.get(item.trap_session_id, 0), item.trap_count
            )
        by_id = {station.id: station for station in stations}
        now = self._clock()
        summaries = [
            self._session_summary(trap, by_id.get(trap.station_id), whole, thresholds, now)
            for trap in sorted(sessions, key=lambda t: t.started_at, reverse=True)
        ]
        return MonitoringStatsResponse(
            total_records=len(items),
            verified_records=len(items),
            pending_records=pending,
            current_trap_total=sum(current.values()),
            new_in_range=sum(item.new_count or 0 for item in items),
            session_total=sum(peak_in_range.values()),
            sessions=summaries,
        )

    @staticmethod
    def _session_summary(
        trap: TrapSession,
        station: Station | None,
        whole: dict[int, tuple[int, int]],
        thresholds: Sequence[ThresholdRow],
        now: datetime,
    ) -> TrapSessionSummaryItem:
        count, final = whole.get(trap.id, (0, 0))
        end = trap.ended_at or now
        return TrapSessionSummaryItem(
            session=TrapSessionResponse.from_model(trap),
            station=StationDetailResponse.from_model(station) if station else None,
            record_count=count,
            final_count=final,
            peak_level=level_for_count(final, _levels(thresholds)),
            days=max(1, round((end - trap.started_at).total_seconds() / 86400)),
        )

    async def plots(self, flt: MonitoringFilter) -> list[PlotComparisonResponse]:
        async with self.session.begin():
            thresholds = await self.repo.thresholds()
            plots = await self.repo.plots(flt.farm_id)
            stations = await self.repo.stations(ObservationScope(farm_id=flt.farm_id))
            current = await self.repo.latest_counts_in_active_sessions([s.id for s in stations])
            items = await self._observations(
                MonitoringFilter(
                    farm_id=flt.farm_id,
                    trap_session_id=flt.trap_session_id,
                    verification=flt.verification,
                    risk_level=flt.risk_level,
                    date_from=flt.date_from,
                    date_to=flt.date_to,
                ),
                thresholds,
            )
        levels = _levels(thresholds)
        result: list[PlotComparisonResponse] = []
        for plot in plots:
            plot_stations = [s for s in stations if s.plot_id == plot.id]
            latest = [current[s.id] for s in plot_stations if s.id in current]
            in_plot = [item for item in items if item.plot_id == plot.id]
            result.append(
                PlotComparisonResponse(
                    plot_id=to_api_id(plot.id),
                    plot_code=plot.code,
                    plot_name=plot.name,
                    station_count=len(plot_stations),
                    current_count=sum(latest),
                    new_in_range=sum(item.new_count or 0 for item in in_plot),
                    peak_count=max((item.trap_count for item in in_plot), default=0),
                    risk_level=level_for_count(max(latest, default=0), levels),
                    observation_count=len(in_plot),
                    has_current_data=bool(latest),
                )
            )
        return result

    async def activities(self, farm_id: int | None, limit: int) -> list[ActivityResponse]:
        async with self.session.begin():
            rows = await self.repo.activities(farm_id, limit)
        return [
            ActivityResponse(
                id=to_api_id(row.id),
                kind=row.kind,
                title=row.title,
                description=row.description,
                station_id=None if row.station_id is None else to_api_id(row.station_id),
                farm_id=None if row.farm_id is None else to_api_id(row.farm_id),
                link=row.link,
                actor_name=row.actor_name,
                created_at=row.created_at,
            )
            for row in rows
        ]
