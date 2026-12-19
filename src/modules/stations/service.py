"""Stations, station configuration and trap session lifecycle (BE-06).

Transactions: every write runs in one ``session.begin()`` block; integrity
errors are translated by constraint name after the rollback. No device
telemetry is invented: battery, signal and sync data stay as recorded (``NULL``
until a real device integration exists, OD-04). Configuration is the desired
state stored by the backend; nothing is sent to a physical device.

Trap sessions: at most one ``ACTIVE`` session per station (partial unique index
+ row lock on the station). Session intervals are half-open
``[started_at, ended_at)`` and never overlap; an image belongs to the session
whose interval contains its capture time.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from configs.exceptions import (
    AppException,
    ConflictException,
    ErrorCode,
    NotFoundException,
)
from src.core.security import CurrentUser
from src.db.errors import FOREIGN_KEY_VIOLATION, constraint_name, sqlstate
from src.db.models import Plot, Station, StationConfig, TrapSession
from src.db.models.enums import (
    ActivityKind,
    CaptureFrequency,
    DeviceStatus,
    RiskLevel,
    SyncStatus,
    TrapSessionStatus,
)
from src.modules.common import (
    LOCAL_TZ,
    field_conflict,
    field_invalid,
    level_for_count,
    max_risk,
    new_activity,
)
from src.modules.detections.schemas import CaptureImageResponse
from src.modules.farms.schemas import FarmDetailResponse
from src.modules.images.service import ImageUrlService
from src.modules.monitoring.service import MonitoringService
from src.modules.plots.schemas import PlotDetailResponse
from src.modules.stations.repository import StationRepository
from src.modules.stations.schemas import (
    StationConfigurationResponse,
    StationConfigurationUpdateRequest,
    StationCreateRequest,
    StationDetailResponse,
    StationUpdateRequest,
    TrapSessionCloseRequest,
    TrapSessionCreateRequest,
    TrapSessionResponse,
    TrapSessionSummaryResponse,
    from_hhmm,
)
from src.modules.stations.snapshot_schemas import StationSnapshotResponse
from src.utils.clock import Clock, utc_now
from src.utils.text import matches_search

# A station counts as "synced recently" within this window (frontend RECENT_SYNC_HOURS).
RECENT_SYNC = timedelta(hours=24)
# Client clocks may run slightly ahead; later timestamps are refused.
CLOCK_SKEW = timedelta(minutes=5)
SESSION_CODE_MAX = 32


@dataclass(frozen=True, slots=True)
class FarmStationStats:
    station_count: int
    risk_level: RiskLevel
    latest_total_count: int


def _not_found() -> NotFoundException:
    return NotFoundException(ErrorCode.STATION_NOT_FOUND)


def _check_manual_status(status: DeviceStatus, *, current: DeviceStatus | None) -> None:
    """ONLINE is reported by a device, never declared by a user (OD-04: no device
    sync yet). Keeping an unchanged status is allowed."""
    if status == DeviceStatus.ONLINE and current != DeviceStatus.ONLINE:
        raise field_invalid(ErrorCode.DEVICE_STATUS_NOT_MANUAL, "deviceStatus")


def _station_point(plot: Plot, index: int) -> dict[str, float] | None:
    """Default position on the orchard schematic (same layout as the frontend mock)."""
    area = plot.schematic
    if not area:
        return None
    return {
        "x": round(min(0.95, area["x"] + area["w"] * (0.3 + 0.35 * (index % 2))), 4),
        "y": round(min(0.95, area["y"] + area["h"] * (0.3 + 0.25 * (index % 3))), 4),
    }


def _plot_center(plot: Plot) -> dict[str, float] | None:
    area = plot.schematic
    if not area:
        return None
    return {"x": area["x"] + area["w"] * 0.5, "y": area["y"] + area["h"] * 0.5}


def _translate(exc: IntegrityError) -> AppException | None:
    name = constraint_name(exc)
    if name == "uq_stations_code":
        return field_conflict(ErrorCode.STATION_CODE_EXISTS, "code")
    if name == "uq_station_configs_device_code":
        return field_conflict(ErrorCode.DEVICE_CODE_EXISTS, "deviceCode")
    if name == "fk_stations_plot_id_plots":
        return field_invalid(ErrorCode.PLOT_NOT_IN_FARM, "plotId")
    if name in ("uq_trap_sessions_one_active_per_station", "uq_trap_sessions_code"):
        return ConflictException(ErrorCode.TRAP_SESSION_CONFLICT)
    if sqlstate(exc) == FOREIGN_KEY_VIOLATION:
        return ConflictException(ErrorCode.STATION_HAS_HISTORY)
    return None


class StationService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        images: ImageUrlService | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self.session = session
        self.repo = StationRepository(session)
        self.images = images
        # Snapshots with latestRecord/latestImage need the image URL service.
        self.monitoring = (
            None if images is None else MonitoringService(session, images, clock=clock)
        )
        self._clock = clock

    # ================================================================== reads
    async def list_snapshots(
        self,
        *,
        farm_id: int | None = None,
        plot_id: int | None = None,
        device_status: DeviceStatus | None = None,
        risk_level: RiskLevel | None = None,
        search: str | None = None,
    ) -> list[StationSnapshotResponse]:
        stations = await self.repo.list_stations(farm_id=farm_id, plot_id=plot_id)
        if device_status is not None:
            stations = [s for s in stations if s.device_status == device_status]
        snapshots = await self._snapshots(stations)
        return [
            snap
            for snap in snapshots
            if (risk_level is None or snap.risk_level == risk_level)
            and matches_search(
                search,
                snap.station.code,
                snap.station.name,
                snap.plot.name if snap.plot else None,
                snap.farm.name if snap.farm else None,
            )
        ]

    async def get_snapshot(self, station_id: int) -> StationSnapshotResponse:
        station = await self.repo.get_station(station_id)
        if station is None:
            raise _not_found()
        (snapshot,) = await self._snapshots([station])
        return snapshot

    async def farm_stats(self, farm_ids: Sequence[int]) -> dict[int, FarmStationStats]:
        """Station count, highest current risk and latest total count per farm."""
        stats: dict[int, FarmStationStats] = {}
        if not farm_ids:
            return stats
        stations = [s for s in await self.repo.list_stations() if s.farm_id in set(farm_ids)]
        counts = await self.repo.latest_counts_in_active_sessions([s.id for s in stations])
        thresholds = await self.repo.thresholds()
        for farm_id in farm_ids:
            own = [s for s in stations if s.farm_id == farm_id]
            values = [counts.get(s.id, 0) for s in own]
            stats[farm_id] = FarmStationStats(
                station_count=len(own),
                risk_level=max_risk(level_for_count(v, thresholds) for v in values),
                latest_total_count=sum(values),
            )
        return stats

    async def get_configuration(self, station_id: int) -> StationConfigurationResponse:
        config = await self.repo.get_config(station_id)
        if config is None:
            if await self.repo.get_station(station_id) is None:
                raise _not_found()
            raise NotFoundException(message="Trạm chưa có cấu hình thiết bị.")
        return StationConfigurationResponse.from_model(config)

    async def list_trap_sessions(self, station_id: int) -> list[TrapSessionSummaryResponse]:
        station = await self.repo.get_station(station_id)
        if station is None:
            raise _not_found()
        sessions = await self.repo.list_sessions(station_id)
        ids = [s.id for s in sessions]
        stats = await self.repo.session_observation_stats(ids)
        journals = await self.repo.journal_ids_for_sessions(ids)
        thresholds = await self.repo.thresholds()
        active = next((s.id for s in sessions if s.status == TrapSessionStatus.ACTIVE), None)
        last_capture = (await self.repo.last_captures([station_id])).get(station_id)
        station_out = StationDetailResponse.from_model(
            station, current_session_id=active, last_capture_at=last_capture
        )
        now = self._clock()
        result: list[TrapSessionSummaryResponse] = []
        for trap in sessions:
            record_count, final_count = stats.get(trap.id, (0, 0))
            end = trap.ended_at or now
            days = max(1, round((end - trap.started_at).total_seconds() / 86400))
            result.append(
                TrapSessionSummaryResponse(
                    session=TrapSessionResponse.from_model(trap, journal_id=journals.get(trap.id)),
                    station=station_out,
                    record_count=record_count,
                    final_count=final_count,
                    peak_level=level_for_count(final_count, thresholds),
                    days=days,
                )
            )
        return result

    # ================================================================== writes
    async def create(
        self, payload: StationCreateRequest, user: CurrentUser
    ) -> StationDetailResponse:
        _check_manual_status(payload.device_status, current=None)
        async with self._transaction():
            if await self.repo.station_code_exists(payload.code):
                raise field_conflict(ErrorCode.STATION_CODE_EXISTS, "code")
            plot = await self._plot_in_farm(payload.plot_id, payload.farm_id)
            if await self.repo.device_code_taken(payload.device_code, station_id=None):
                raise field_conflict(ErrorCode.DEVICE_CODE_EXISTS, "deviceCode")
            settings = await self.repo.app_settings()
            now = self._clock()
            index = await self.repo.count_stations_in_plot(plot.id)
            station = Station(
                code=payload.code,
                name=payload.name,
                farm_id=payload.farm_id,
                plot_id=plot.id,
                device_status=payload.device_status,
                sync_status=SyncStatus.NEVER,
                latitude=payload.lat,
                longitude=payload.lng,
                schematic=_station_point(plot, index),
                installed_at=now,
                note=payload.note,
            )
            await self.repo.add(station)
            capture_times = from_hhmm(payload.capture_times) or (
                list(settings.default_capture_times) if settings else []
            )
            frequency = settings.default_capture_frequency if settings else CaptureFrequency.DAILY
            config = StationConfig(
                station_id=station.id,
                device_code=payload.device_code,
                install_position=payload.install_position,
                capture_times=capture_times,
                capture_frequency=frequency,
            )
            trap = TrapSession(
                code=await self._new_session_code(station, now),
                station_id=station.id,
                started_at=now,
                status=TrapSessionStatus.ACTIVE,
                note="Tấm bẫy đầu tiên khi lắp đặt trạm.",
            )
            activity = new_activity(
                user,
                ActivityKind.SYSTEM,
                f"Thêm trạm {station.code}",
                f"{station.name} — {plot.name}.",
                farm_id=station.farm_id,
                station_id=station.id,
                link=f"/stations/{station.id}",
            )
            await self.repo.add(config, trap, activity)
            await self.session.refresh(station)
            result = StationDetailResponse.from_model(station, current_session_id=trap.id)

        return result

    async def update(self, station_id: int, payload: StationUpdateRequest) -> StationDetailResponse:
        async with self._transaction():
            station = await self.repo.get_station(station_id, for_update=True)
            if station is None:
                raise _not_found()
            _check_manual_status(payload.device_status, current=station.device_status)
            if await self.repo.station_code_exists(payload.code, exclude_id=station_id):
                raise field_conflict(ErrorCode.STATION_CODE_EXISTS, "code")
            plot = await self._plot_in_farm(payload.plot_id, payload.farm_id)
            moved = (station.farm_id, station.plot_id) != (payload.farm_id, plot.id)
            if moved and await self.repo.station_has_history(station_id):
                raise ConflictException(
                    ErrorCode.STATION_HAS_HISTORY,
                    "Trạm đã có dữ liệu giám sát, không thể chuyển sang vườn hoặc lô khác.",
                )
            if await self.repo.device_code_taken(payload.device_code, station_id=station_id):
                raise field_conflict(ErrorCode.DEVICE_CODE_EXISTS, "deviceCode")
            station.code = payload.code
            station.name = payload.name
            station.farm_id = payload.farm_id
            station.plot_id = plot.id
            station.device_status = payload.device_status
            station.latitude = payload.lat
            station.longitude = payload.lng
            station.note = payload.note
            if moved:
                station.schematic = _plot_center(plot)
            config = await self.repo.get_config(station_id)
            if config is not None:
                config.device_code = payload.device_code
                config.install_position = payload.install_position
                if payload.capture_times:
                    config.capture_times = from_hhmm(payload.capture_times)
            await self.session.flush()
            await self.session.refresh(station)
            active = (await self.repo.active_sessions([station_id])).get(station_id)
            last_capture = (await self.repo.last_captures([station_id])).get(station_id)
            result = StationDetailResponse.from_model(
                station,
                current_session_id=active.id if active else None,
                last_capture_at=last_capture,
            )

        return result

    async def delete(self, station_id: int) -> None:
        """Delete a station without monitoring history (its configuration and empty
        trap sessions go with it; activity rows keep their text)."""
        async with self._transaction():
            station = await self.repo.get_station(station_id, for_update=True)
            if station is None:
                raise _not_found()
            if await self.repo.station_has_history(station_id):
                raise ConflictException(
                    ErrorCode.STATION_HAS_HISTORY,
                    "Trạm đã có dữ liệu giám sát, không thể xóa. "
                    'Hãy chuyển trạng thái sang "Mất kết nối" hoặc "Bảo trì".',
                )
            await self.repo.delete_station(station)

    async def update_configuration(
        self, station_id: int, payload: StationConfigurationUpdateRequest
    ) -> StationConfigurationResponse:
        async with self._transaction():
            station = await self.repo.get_station(station_id, for_update=True)
            if station is None:
                raise _not_found()
            if await self.repo.device_code_taken(payload.device_code, station_id=station_id):
                raise field_conflict(ErrorCode.DEVICE_CODE_EXISTS, "deviceCode")
            existing = await self.repo.get_config(station_id)
            config = existing or StationConfig(station_id=station_id)
            config.device_code = payload.device_code
            config.firmware_version = payload.firmware_version or None
            config.install_position = payload.install_position
            config.pole_height_m = payload.pole_height_m
            config.capture_times = from_hhmm(payload.capture_times)
            config.capture_frequency = payload.capture_frequency
            config.flash_enabled = payload.flash_enabled
            config.sync_method = payload.sync_method
            if existing is None:
                await self.repo.add(config)
            await self.session.flush()
            await self.session.refresh(config)
            result = StationConfigurationResponse.from_model(config)

        return result

    async def start_trap_session(
        self, station_id: int, payload: TrapSessionCreateRequest, user: CurrentUser
    ) -> TrapSessionResponse:
        """Close the current ACTIVE session (if any) at ``startedAt`` and open a new one."""
        now = self._clock()
        started_at = (payload.started_at or now).astimezone(UTC)
        self._not_in_future(started_at, now, "startedAt")
        async with self._transaction():
            trap = await self.open_trap_session_in_transaction(
                user, station_id, started_at, payload.trap_type, payload.note
            )
            result = TrapSessionResponse.from_model(trap)

        return result

    async def open_trap_session_in_transaction(
        self,
        user: CurrentUser,
        station_id: int,
        started_at: datetime,
        trap_type: str,
        note: str,
        *,
        field: str = "startedAt",
        journal_code: str | None = None,
    ) -> TrapSession:
        """Trap replacement inside the caller's transaction (TRAP-01, JRN-03 BE-08).

        Locks the station row, closes the ACTIVE session at ``started_at`` and opens a
        new ACTIVE one: never two ACTIVE sessions (row lock + partial unique index).
        """
        self._not_in_future(started_at, self._clock(), field)
        # Row lock: concurrent requests for one station run one after another.
        station = await self.repo.get_station(station_id, for_update=True)
        if station is None:
            raise _not_found()
        active = (await self.repo.active_sessions([station_id])).get(station_id)
        if active is not None:
            await self._check_can_end(active, started_at, field)
            await self.repo.close_session(active, started_at)
        else:
            latest_end = await self.repo.latest_session_end(station_id)
            latest_start = await self.repo.latest_session_start(station_id)
            if (latest_end and started_at < latest_end) or (
                latest_start and started_at <= latest_start
            ):
                raise field_invalid(
                    ErrorCode.INVALID_TRAP_SESSION_TIME,
                    field,
                    "Phiên bẫy mới không được chồng lấn thời gian với phiên trước.",
                )
        trap = TrapSession(
            code=await self._new_session_code(station, started_at),
            station_id=station_id,
            started_at=started_at,
            status=TrapSessionStatus.ACTIVE,
            trap_type=trap_type,
            note=note,
        )
        description = f"Phiên {trap.code}."
        if journal_code:
            description = f"Phiên {trap.code} (nhật ký {journal_code})."
        activity = new_activity(
            user,
            ActivityKind.TRAP_REPLACEMENT,
            f"{'Thay tấm bẫy' if active else 'Bắt đầu phiên bẫy'} tại {station.code}",
            description,
            farm_id=station.farm_id,
            station_id=station_id,
            link=f"/stations/{station_id}",
        )
        await self.repo.add(trap, activity)
        await self.session.refresh(trap)
        return trap

    async def revert_trap_session_in_transaction(self, session_id: int) -> None:
        """Undo a trap replacement inside the caller's transaction (JRN-05).

        Only the station's ACTIVE session without any photo can be removed; the
        session it closed (ended exactly at its start) becomes ACTIVE again. The
        caller deletes the journal referencing the session first.
        """
        trap = await self.repo.get_session(session_id)
        if trap is None:
            raise NotFoundException(ErrorCode.TRAP_SESSION_NOT_FOUND)
        await self.repo.get_station(trap.station_id, for_update=True)
        await self.session.refresh(trap)
        if await self.repo.last_capture_in_session(trap.id) is not None:
            raise ConflictException(ErrorCode.TRAP_SESSION_HAS_IMAGES)
        if trap.status is not TrapSessionStatus.ACTIVE:
            raise ConflictException(
                ErrorCode.TRAP_SESSION_CONFLICT,
                "Phiên bẫy do nhật ký này tạo đã được thay tiếp, không thể hoàn tác.",
            )
        previous = await self.repo.session_ended_at(trap.station_id, trap.started_at)
        await self.repo.delete_session(trap)
        if previous is not None:
            previous.status = TrapSessionStatus.ACTIVE
            previous.ended_at = None
            await self.session.flush()

    async def close_trap_session(
        self, session_id: int, payload: TrapSessionCloseRequest
    ) -> TrapSessionResponse:
        now = self._clock()
        ended_at = (payload.ended_at or now).astimezone(UTC)
        self._not_in_future(ended_at, now, "endedAt")
        async with self._transaction():
            trap = await self.repo.get_session(session_id)
            if trap is None:
                raise NotFoundException(ErrorCode.TRAP_SESSION_NOT_FOUND)
            await self.repo.get_station(trap.station_id, for_update=True)
            await self.session.refresh(trap)
            if trap.status != TrapSessionStatus.ACTIVE:
                raise ConflictException(ErrorCode.TRAP_SESSION_CLOSED)
            await self._check_can_end(trap, ended_at, "endedAt")
            if payload.note is not None:
                trap.note = payload.note
            await self.repo.close_session(trap, ended_at)
            await self.session.refresh(trap)
            journals = await self.repo.journal_ids_for_sessions([trap.id])
            result = TrapSessionResponse.from_model(trap, journal_id=journals.get(trap.id))

        return result

    # ================================================================== helpers
    @asynccontextmanager
    async def _transaction(self) -> AsyncGenerator[None]:
        """One transaction; known constraint violations become API errors."""
        try:
            async with self.session.begin():
                yield
        except IntegrityError as exc:
            translated = _translate(exc)
            if translated is None:
                raise
            raise translated from exc

    async def _snapshots(self, stations: Sequence[Station]) -> list[StationSnapshotResponse]:
        ids = [s.id for s in stations]
        farms = await self.repo.get_farms({s.farm_id for s in stations})
        plots = await self.repo.get_plots({s.plot_id for s in stations})
        active = await self.repo.active_sessions(ids)
        counts = await self.repo.latest_counts_in_active_sessions(ids)
        captures = await self.repo.last_captures(ids)
        journals = await self.repo.journal_ids_for_sessions([s.id for s in active.values()])
        thresholds = await self.repo.thresholds()
        latest = await self.monitoring.latest_records(ids) if self.monitoring else {}
        photos = await self.repo.images_with_detections(
            [int(record.image_id) for record, _, _ in latest.values()]
        )
        now = self._clock()
        snapshots: list[StationSnapshotResponse] = []
        for station in stations:
            current = active.get(station.id)
            count = counts.get(station.id, 0)
            record, bucket, key = latest.get(station.id, (None, "", ""))
            photo = photos.get(int(record.image_id)) if record else None
            latest_image = (
                CaptureImageResponse.from_model(
                    photo[0], photo[1], self.images.url_for(bucket, key)
                )
                if photo and self.images
                else None
            )
            farm = farms.get(station.farm_id)
            plot = plots.get(station.plot_id)
            snapshots.append(
                StationSnapshotResponse(
                    station=StationDetailResponse.from_model(
                        station,
                        current_session_id=current.id if current else None,
                        last_capture_at=captures.get(station.id),
                    ),
                    farm=FarmDetailResponse.from_model(farm) if farm else None,
                    plot=PlotDetailResponse.from_model(plot) if plot else None,
                    current_session=(
                        TrapSessionResponse.from_model(current, journal_id=journals.get(current.id))
                        if current
                        else None
                    ),
                    latest_record=record,
                    latest_image=latest_image,
                    latest_count=count,
                    has_current_data=station.id in counts,
                    risk_level=level_for_count(count, thresholds),
                    synced_recently=bool(
                        station.last_sync_at and now - station.last_sync_at <= RECENT_SYNC
                    ),
                )
            )
        return snapshots

    async def _plot_in_farm(self, plot_id: int, farm_id: int) -> Plot:
        plot = await self.repo.get_plot_in_farm(plot_id, farm_id)
        if plot is not None:
            return plot
        if not await self.repo.farm_exists(farm_id):
            raise field_invalid(ErrorCode.FARM_NOT_FOUND, "farmId")
        raise field_invalid(ErrorCode.PLOT_NOT_IN_FARM, "plotId")

    async def _check_can_end(self, trap: TrapSession, end: datetime, field: str) -> None:
        if end <= trap.started_at:
            raise field_invalid(
                ErrorCode.INVALID_TRAP_SESSION_TIME,
                field,
                "Thời điểm kết thúc phải sau thời điểm bắt đầu của phiên bẫy hiện tại.",
            )
        last_capture = await self.repo.last_capture_in_session(trap.id)
        if last_capture is not None and last_capture >= end:
            raise field_invalid(
                ErrorCode.INVALID_TRAP_SESSION_TIME,
                field,
                "Phiên bẫy hiện tại đã có ảnh chụp sau thời điểm này.",
            )

    @staticmethod
    def _not_in_future(value: datetime, now: datetime, field: str) -> None:
        if value > now + CLOCK_SKEW:
            raise field_invalid(
                ErrorCode.INVALID_TRAP_SESSION_TIME, field, "Thời điểm không được ở tương lai."
            )

    async def _new_session_code(self, station: Station, started_at: datetime) -> str:
        """``TS-<station code>-<YYYYMMDD local>``, suffixed ``-2``, ``-3``... if taken."""
        day = started_at.astimezone(LOCAL_TZ).strftime("%Y%m%d")
        base = f"TS-{station.code}-{day}"
        if len(base) + 4 > SESSION_CODE_MAX:
            base = f"TS-{station.id}-{day}"
        taken = await self.repo.session_codes_like(base)
        if base not in taken:
            return base
        suffix = 2
        while f"{base}-{suffix}" in taken:
            suffix += 1
        return f"{base}-{suffix}"
