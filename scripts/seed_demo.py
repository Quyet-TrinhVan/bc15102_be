"""Explicit demo seed: master data for the AgriGuard AI demo (BE-06).

Usage (development database from .env)::

    uv run python -m scripts.seed_demo

Isolated test database::

    uv run --env-file .env.test python -m scripts.seed_demo

What it creates (DEMO data, taken from the frontend "Vườn cam Cao Phong" seed;
not operational data): one region, one farm, two plots, two stations with their
desired configuration, one ACTIVE trap session per station, the alert
thresholds NORMAL 0 / WATCH 3 / WARNING 5 / CRITICAL 7 (DEMO_DEFAULT, Owner
decision OD-05; not validated by an agronomist) and the application settings.

Rules:
- Never runs at application startup; refused when ``APP_ENV=production``.
- Insert-only and idempotent: a row whose natural key exists is kept as is
  (user edits are never overwritten); nothing is deleted.
- One transaction: either everything missing is created or nothing is.
- No detections, boxes, monitoring records, alerts, images or device telemetry:
  stations start ``OFFLINE`` / ``NEVER`` synced with unknown battery and signal.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from configs.database import Database
from configs.settings import Settings, get_settings
from src.db.models import (
    AlertThreshold,
    AppSettings,
    Farm,
    Plot,
    Region,
    Station,
    StationConfig,
    TrapSession,
    metadata,
)
from src.db.models.enums import (
    CaptureFrequency,
    DeviceStatus,
    FarmStatus,
    RiskLevel,
    SyncStatus,
    TrapSessionStatus,
)
from src.modules.common import LOCAL_TZ

SEED_ACTOR = "seed_demo"
TRAP_TYPE = "Bẫy dính màu vàng 20×25 cm"
CENTER = (20.7045, 105.3285)

REGION = {
    "code": "REG-CP",
    "name": "Vùng trồng cam Cao Phong",
    "province": "Phú Thọ",
    "center_lat": CENTER[0],
    "center_lng": CENTER[1],
}
FARM = {
    "code": "FARM-CP-001",
    "name": "Vườn cam Cao Phong",
    "address": "Xã Cao Phong, tỉnh Phú Thọ",
    "province": "Phú Thọ",
    "area_ha": 2.5,
    "crop": "Cam",
    "varieties": ["Cam lòng vàng", "Cam V2"],
    "owner_name": "Nguyễn Văn Hùng",
    "status": FarmStatus.ACTIVE,
    "latitude": CENTER[0],
    "longitude": CENTER[1],
    "image_ref": "illustration:orchard",
    "description": (
        "Vườn cam thử nghiệm trạm bẫy dính thông minh (dữ liệu demo). Hai trạm giám sát "
        "đặt tại hai lô sản xuất."
    ),
}
PLOTS = [
    {
        "code": "PLOT-A",
        "name": "Lô cam A",
        "area_ha": 1.5,
        "variety": "Cam lòng vàng",
        "planting_year": 2019,
        "tree_count": 600,
        "schematic": {"x": 0.06, "y": 0.12, "w": 0.52, "h": 0.76},
        "boundary": [
            {"lat": 20.7058, "lng": 105.3268},
            {"lat": 20.7058, "lng": 105.3288},
            {"lat": 20.7036, "lng": 105.3288},
            {"lat": 20.7036, "lng": 105.3268},
        ],
        "note": "Lô ven suối, nhiều lộc non đợt cuối năm.",
    },
    {
        "code": "PLOT-B",
        "name": "Lô cam B",
        "area_ha": 1.0,
        "variety": "Cam V2",
        "planting_year": 2020,
        "tree_count": 400,
        "schematic": {"x": 0.62, "y": 0.2, "w": 0.32, "h": 0.62},
        "boundary": [
            {"lat": 20.7055, "lng": 105.329},
            {"lat": 20.7055, "lng": 105.3304},
            {"lat": 20.7039, "lng": 105.3304},
            {"lat": 20.7039, "lng": 105.329},
        ],
        "note": "Lô trên đồi, thoáng gió.",
    },
]


@dataclass(frozen=True)
class StationSpec:
    code: str
    name: str
    plot_code: str
    latitude: float
    longitude: float
    schematic: dict[str, float]
    note: str
    device_code: str
    install_position: str
    pole_height_m: float


STATIONS = (
    StationSpec(
        code="CP-01",
        name="Trạm giám sát 01",
        plot_code="PLOT-A",
        latitude=20.7047,
        longitude=105.3278,
        schematic={"x": 0.3, "y": 0.48},
        note="Đặt giữa lô A, cao 1,8 m so với mặt đất.",
        device_code="AGT-CAM-2611-001",
        install_position="Giữa Lô A, hàng 12 – cây 08, hướng camera Bắc",
        pole_height_m=1.8,
    ),
    StationSpec(
        code="CP-02",
        name="Trạm giám sát 02",
        plot_code="PLOT-B",
        latitude=20.7047,
        longitude=105.3297,
        schematic={"x": 0.78, "y": 0.5},
        note="Đặt rìa lô B hướng đông, cao 2,0 m.",
        device_code="AGT-CAM-2611-002",
        install_position="Rìa đông Lô B, hàng 03 – cây 15, hướng camera Tây",
        pole_height_m=2.0,
    ),
)
# DEMO_DEFAULT thresholds (OD-05): demo values, not agronomic recommendations.
THRESHOLDS = [
    (RiskLevel.NORMAL, "Bình thường", 0, "Mật độ thấp, tiếp tục giám sát định kỳ."),
    (
        RiskLevel.WATCH,
        "Cần theo dõi",
        3,
        "Mật độ bắt đầu tăng, kiểm tra lộc non và theo dõi sát diễn biến.",
    ),
    (RiskLevel.WARNING, "Cảnh báo", 5, "Mật độ tăng rõ, cần kiểm tra và xác minh thực địa."),
    (
        RiskLevel.CRITICAL,
        "Cảnh báo cao",
        7,
        "Vượt ngưỡng giám sát demo, ưu tiên kiểm tra thực địa và tham vấn cán bộ BVTV.",
    ),
]
THRESHOLD_NOTE = " [DEMO_DEFAULT — giá trị demo, chưa được chuyên gia xác nhận]"

SEEDED_TABLES = (
    "regions",
    "farms",
    "plots",
    "stations",
    "station_configs",
    "trap_sessions",
    "alert_thresholds",
    "app_settings",
)


class SeedRefused(RuntimeError):
    """The seed must not run with this configuration."""


@dataclass
class SeedReport:
    before: dict[str, int] = field(default_factory=dict)
    created: dict[str, int] = field(default_factory=dict)
    after: dict[str, int] = field(default_factory=dict)

    def add(self, table: str) -> None:
        self.created[table] = self.created.get(table, 0) + 1


async def _counts(session: AsyncSession, tables: Sequence[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for name in tables:
        table = metadata.tables[name]
        counts[name] = int(await session.scalar(select(func.count()).select_from(table)) or 0)
    return counts


async def seed_demo(database: Database, settings: Settings, *, now: datetime) -> SeedReport:
    """Create the missing demo rows in one transaction and report the counts."""
    if settings.is_production:
        raise SeedRefused("the demo seed is refused when APP_ENV=production")
    report = SeedReport()
    async with database.session() as session, session.begin():
        report.before = await _counts(session, SEEDED_TABLES)
        await _seed(session, report, now)
        await session.flush()
        report.after = await _counts(session, SEEDED_TABLES)
    for name in SEEDED_TABLES:
        report.created.setdefault(name, 0)
    return report


async def _seed(session: AsyncSession, report: SeedReport, now: datetime) -> None:
    region = await session.scalar(select(Region).where(Region.code == REGION["code"]))
    if region is None:
        region = Region(**REGION)
        session.add(region)
        await session.flush()
        report.add("regions")

    farm = await session.scalar(select(Farm).where(Farm.code == FARM["code"]))
    if farm is None:
        farm = Farm(region_id=region.id, **FARM)
        session.add(farm)
        await session.flush()
        report.add("farms")

    plots: dict[str, Plot] = {}
    for spec in PLOTS:
        plot = await session.scalar(
            select(Plot).where(Plot.farm_id == farm.id, Plot.code == spec["code"])
        )
        if plot is None:
            plot = Plot(farm_id=farm.id, **spec)
            session.add(plot)
            await session.flush()
            report.add("plots")
        plots[str(spec["code"])] = plot

    for station_spec in STATIONS:
        await _seed_station(session, report, station_spec, farm, plots, now)

    existing_levels = set(await session.scalars(select(AlertThreshold.level)))
    for level, label, minimum, description in THRESHOLDS:
        if level not in existing_levels:
            session.add(
                AlertThreshold(
                    level=level,
                    label=label,
                    min_count=minimum,
                    description=description + THRESHOLD_NOTE,
                    updated_by=SEED_ACTOR,
                    updated_at=now,
                )
            )
            report.add("alert_thresholds")

    if await session.get(AppSettings, 1) is None:
        session.add(
            AppSettings(
                id=1,
                notify_in_app=True,
                notify_email_simulated=True,
                notify_sms_simulated=False,
                min_alert_level=RiskLevel.WATCH,
                daily_digest=True,
                digest_time=time(18, 0),
                default_capture_times=[time(7, 0)],
                default_capture_frequency=CaptureFrequency.DAILY,
                trap_replacement_days=10,
                sync_reminder_hours=24,
                updated_by=SEED_ACTOR,
                updated_at=now,
            )
        )
        report.add("app_settings")


async def _seed_station(
    session: AsyncSession,
    report: SeedReport,
    spec: StationSpec,
    farm: Farm,
    plots: dict[str, Plot],
    now: datetime,
) -> None:
    station = await session.scalar(select(Station).where(Station.code == spec.code))
    if station is None:
        plot = plots[spec.plot_code]
        station = Station(
            code=spec.code,
            name=spec.name,
            farm_id=farm.id,
            plot_id=plot.id,
            # No device integration yet (OD-04): no claimed connectivity or telemetry.
            device_status=DeviceStatus.OFFLINE,
            sync_status=SyncStatus.NEVER,
            latitude=spec.latitude,
            longitude=spec.longitude,
            schematic=dict(spec.schematic),
            installed_at=now,
            note=spec.note,
        )
        session.add(station)
        await session.flush()
        report.add("stations")

    if await session.get(StationConfig, station.id) is None:
        taken = await session.scalar(
            select(StationConfig.station_id).where(StationConfig.device_code == spec.device_code)
        )
        session.add(
            StationConfig(
                station_id=station.id,
                # Never steal a device code that a user assigned to another station.
                device_code="" if taken is not None else spec.device_code,
                install_position=spec.install_position,
                pole_height_m=spec.pole_height_m,
                capture_times=[time(7, 0)],
                capture_frequency=CaptureFrequency.DAILY,
                flash_enabled=True,
            )
        )
        report.add("station_configs")

    has_session = await session.scalar(
        select(func.count()).select_from(TrapSession).where(TrapSession.station_id == station.id)
    )
    if not has_session:
        day = now.astimezone(LOCAL_TZ).strftime("%Y%m%d")
        session.add(
            TrapSession(
                code=f"TS-{station.code}-{day}",
                station_id=station.id,
                started_at=now,
                status=TrapSessionStatus.ACTIVE,
                trap_type=TRAP_TYPE,
                note="Phiên bẫy demo tạo bởi lệnh seed.",
            )
        )
        report.add("trap_sessions")


def _print_report(report: SeedReport, settings: Settings) -> None:
    target = f"{settings.DB_HOST}:{settings.DB_PORT}/{settings.DB_NAME}"
    print(f"Demo seed: env={settings.APP_ENV} database={target}")
    print(f"{'table':<18}{'before':>8}{'created':>9}{'after':>7}")
    for name in SEEDED_TABLES:
        before, created, after = report.before[name], report.created[name], report.after[name]
        print(f"{name:<18}{before:>8}{created:>9}{after:>7}")


async def _main(settings: Settings) -> int:
    database = Database(settings, application_name="agriguard-seed-demo")
    try:
        health = await database.check_health()
        if health.status != "up":
            print(f"Database not reachable ({health.reason}); nothing was seeded.", file=sys.stderr)
            return 1
        report = await seed_demo(database, settings, now=datetime.now(UTC))
    finally:
        await database.dispose()
    _print_report(report, settings)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError as exc:
        # Only messages and field names: input values may be secrets.
        for error in exc.errors(include_input=False, include_url=False):
            print(f"Invalid settings: {error['msg']}", file=sys.stderr)
        return 2
    if settings.is_production:
        print("Refused: the demo seed never runs when APP_ENV=production.", file=sys.stderr)
        return 2
    return asyncio.run(_main(settings))


if __name__ == "__main__":
    raise SystemExit(main())
