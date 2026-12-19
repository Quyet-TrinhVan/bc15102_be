"""Station, station configuration and trap session schemas.

Frontend types: ``Station``, ``StationInput``, ``StationSnapshot``,
``StationConfiguration``, ``StationConfigInput``, ``TrapSession``,
``TrapSessionSummary``. Differences (ADAPT, documented in
docs/api/FRONTEND_BACKEND_MAPPING.md):

- Device telemetry that the backend has never received is ``null``
  (``batteryPercent``, ``signalLabel``, ``lastSyncAt``, ``firmwareVersion``...).
- ``TrapSession.imageSeed`` (mock SVG generator) is not provided.
- ``StationSnapshot`` lives in ``snapshot_schemas`` (it embeds monitoring and
  image schemas).
"""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Annotated, Self

from pydantic import AfterValidator, AwareDatetime, Field, StringConstraints

from src.core.ids import EntityId, to_api_id
from src.core.schemas import ApiSchema
from src.db.models import Station, StationConfig, TrapSession
from src.db.models.enums import (
    CaptureFrequency,
    DeviceStatus,
    RiskLevel,
    SyncStatus,
    TrapSessionOrigin,
    TrapSessionStatus,
)
from src.modules.farms.schemas import (
    EntityCode,
    GeoPoint,
    Latitude,
    Longitude,
    Name,
    Text200,
)

_HHMM = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
Text64 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)]
Note = Annotated[str, StringConstraints(max_length=5000)]


def _capture_times(values: list[str]) -> list[str]:
    for value in values:
        if not _HHMM.fullmatch(value):
            raise ValueError("capture times must be HH:mm (00:00-23:59)")
    if len(set(values)) != len(values):
        raise ValueError("capture times must not repeat")
    return sorted(values)


CaptureTimes = Annotated[list[str], Field(max_length=24), AfterValidator(_capture_times)]


def to_hhmm(values: list[time]) -> list[str]:
    return [value.strftime("%H:%M") for value in sorted(values)]


def from_hhmm(values: list[str]) -> list[time]:
    return [time.fromisoformat(value) for value in values]


class StationCreateRequest(ApiSchema):
    """Frontend ``StationInput``. An empty ``captureTimes`` uses the default
    schedule of the application settings."""

    code: EntityCode
    name: Name
    farm_id: EntityId
    plot_id: EntityId
    device_status: DeviceStatus
    lat: Latitude
    lng: Longitude
    note: Note = ""
    device_code: Text64 = ""
    install_position: Text200 = ""
    capture_times: CaptureTimes = Field(default_factory=list)


class StationUpdateRequest(StationCreateRequest):
    """Same fields as create. Moving a station with monitoring history to another
    farm or plot is refused (409 ``STATION_HAS_HISTORY``)."""


class SchematicPoint(ApiSchema):
    x: float
    y: float


class StationDetailResponse(ApiSchema):
    """Frontend ``Station``."""

    id: str
    code: str
    name: str
    farm_id: str
    plot_id: str
    device_status: DeviceStatus
    sync_status: SyncStatus
    location: GeoPoint
    schematic: SchematicPoint | None
    installed_at: datetime
    last_capture_at: datetime | None = None
    last_sync_at: datetime | None = None
    pending_images: int
    battery_percent: int | None = None
    signal_label: str | None = None
    current_trap_session_id: str | None = None
    note: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(
        cls,
        station: Station,
        *,
        current_session_id: int | None = None,
        last_capture_at: datetime | None = None,
    ) -> Self:
        schematic = station.schematic
        return cls(
            id=to_api_id(station.id),
            code=station.code,
            name=station.name,
            farm_id=to_api_id(station.farm_id),
            plot_id=to_api_id(station.plot_id),
            device_status=station.device_status,
            sync_status=station.sync_status,
            location=GeoPoint(lat=station.latitude, lng=station.longitude),
            schematic=SchematicPoint(x=schematic["x"], y=schematic["y"]) if schematic else None,
            installed_at=station.installed_at,
            last_capture_at=last_capture_at,
            last_sync_at=station.last_sync_at,
            pending_images=station.pending_images,
            battery_percent=station.battery_percent,
            signal_label=station.signal_label,
            current_trap_session_id=(
                to_api_id(current_session_id) if current_session_id is not None else None
            ),
            note=station.note,
            created_at=station.created_at,
            updated_at=station.updated_at,
        )


class TrapSessionResponse(ApiSchema):
    """Frontend ``TrapSession`` (without the mock-only ``imageSeed``)."""

    id: str
    code: str
    station_id: str
    started_at: datetime
    ended_at: datetime | None = None
    status: TrapSessionStatus
    trap_type: str
    journal_id: str | None = None
    note: str
    # FIELD: normal lifecycle; DEMO_HISTORICAL: created for a historical DEMO
    # observation (always CLOSED, not a recorded physical trap sheet). BE-10A.1.
    origin: TrapSessionOrigin = TrapSessionOrigin.FIELD

    @classmethod
    def from_model(cls, session: TrapSession, *, journal_id: int | None = None) -> Self:
        return cls(
            id=to_api_id(session.id),
            code=session.code,
            station_id=to_api_id(session.station_id),
            started_at=session.started_at,
            ended_at=session.ended_at,
            status=session.status,
            trap_type=session.trap_type,
            journal_id=to_api_id(journal_id) if journal_id is not None else None,
            note=session.note,
            origin=session.origin,
        )


class StationConfigurationResponse(ApiSchema):
    """Frontend ``StationConfiguration``: the desired configuration stored by the
    backend. It is not pushed to or acknowledged by a physical device."""

    id: str
    station_id: str
    device_code: str
    firmware_version: str | None
    install_position: str
    pole_height_m: float | None
    capture_times: list[str]
    capture_frequency: CaptureFrequency
    flash_enabled: bool
    sync_method: str
    updated_at: datetime

    @classmethod
    def from_model(cls, config: StationConfig) -> Self:
        return cls(
            id=to_api_id(config.station_id),
            station_id=to_api_id(config.station_id),
            device_code=config.device_code,
            firmware_version=config.firmware_version,
            install_position=config.install_position,
            pole_height_m=config.pole_height_m,
            capture_times=to_hhmm(config.capture_times),
            capture_frequency=config.capture_frequency,
            flash_enabled=config.flash_enabled,
            sync_method=config.sync_method,
            updated_at=config.updated_at,
        )


class StationConfigurationUpdateRequest(ApiSchema):
    """Frontend ``StationConfigInput``."""

    device_code: Text64 = ""
    firmware_version: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None
    ) = None
    install_position: Text200 = ""
    pole_height_m: Annotated[float, Field(gt=0, le=20)] | None = None
    capture_times: Annotated[CaptureTimes, Field(min_length=1)]
    capture_frequency: CaptureFrequency
    flash_enabled: bool
    sync_method: Text200 = ""


class TrapSessionCreateRequest(ApiSchema):
    """Start a new trap sheet at a station. The current ``ACTIVE`` session (if any)
    is closed at ``startedAt``."""

    started_at: AwareDatetime | None = Field(
        default=None, description="ISO 8601 with offset; default: now."
    )
    trap_type: Text200 = ""
    note: Note = ""


class TrapSessionCloseRequest(ApiSchema):
    ended_at: AwareDatetime | None = Field(
        default=None, description="ISO 8601 with offset; default: now."
    )
    note: Note | None = Field(default=None, description="Replaces the session note when set.")


class TrapSessionSummaryResponse(ApiSchema):
    """Frontend ``TrapSessionSummary``."""

    session: TrapSessionResponse
    station: StationDetailResponse | None = None
    record_count: int
    final_count: int
    peak_level: RiskLevel
    days: int
