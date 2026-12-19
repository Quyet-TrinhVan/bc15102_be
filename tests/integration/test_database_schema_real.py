"""REAL_POSTGRESQL_INTEGRATION: BE-05 business schema on the agriguard-test stack.

Requires `docker compose -p agriguard-test --env-file .env.test up -d postgres`.
Only the isolated test database is used (``tests.support.real_settings`` guard).
Business tables are truncated before and after every data test; the migration
tests create a throwaway database for the fresh-upgrade check and drop it.
No model inference and no MinIO access: object references are plain strings.
Fails (not skips) when the database is unavailable.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import delete, func, inspect, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from configs.database import Database
from configs.settings import APPROVED_MODEL_SHA256, PROJECT_ROOT, Settings
from src.db.models import (
    Activity,
    Alert,
    AlertThreshold,
    AppSettings,
    Attachment,
    Detection,
    DetectionBox,
    Farm,
    Journal,
    Notification,
    NotificationRead,
    Plot,
    Region,
    Station,
    StationConfig,
    TrapImage,
    TrapSession,
    metadata,
)
from src.db.models.enums import (
    ActivityKind,
    AlertStatus,
    BoxSource,
    CaptureFrequency,
    CaptureTimeSource,
    DeviceStatus,
    FarmStatus,
    ImageSource,
    JournalOutcome,
    JournalType,
    NotificationKind,
    RiskLevel,
    TrapSessionOrigin,
    TrapSessionStatus,
    VerificationStatus,
)
from src.infrastructure.inference.schemas import InferenceResult
from tests.support import real_settings

pytestmark = pytest.mark.real_postgresql

BASELINE = "b78b5f088d47"
BUSINESS = "409f024fc5ef"
CORRECTIVE = "7c3e91d2a4b6"
HISTORICAL = "951482655c72"
NOW = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
HCM = ZoneInfo("Asia/Ho_Chi_Minh")

# Counting semantics (docs/api/DETECTION_WORKFLOW.md): observations are
# non-rejected detections; trap count = verified count, else model count;
# new count = increase versus the previous observation of the same trap
# session, NULL when the count went down (cannot be determined).
OBSERVATIONS_SQL = """
SELECT d.id,
       COALESCE(d.verified_count, d.model_pest_count) AS trap_count,
       CASE
         WHEN prev IS NULL THEN COALESCE(d.verified_count, d.model_pest_count)
         WHEN COALESCE(d.verified_count, d.model_pest_count) >= prev
           THEN COALESCE(d.verified_count, d.model_pest_count) - prev
       END AS new_count
FROM (
  SELECT d.*, LAG(COALESCE(d.verified_count, d.model_pest_count)) OVER (
           PARTITION BY i.trap_session_id ORDER BY i.captured_at, i.id) AS prev,
         i.captured_at
  FROM detections d JOIN trap_images i ON i.id = d.trap_image_id
  WHERE d.verification_status <> 'REJECTED'
) AS d
ORDER BY d.captured_at, d.id
"""


# ---------------------------------------------------------------------------
# Fixtures and builders
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def settings() -> Settings:
    return real_settings()


def _alembic_config(settings: Settings) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["settings"] = settings
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="module", autouse=True)
def _schema_at_head(settings: Settings) -> Iterator[None]:
    command.upgrade(_alembic_config(settings), "head")
    yield
    command.upgrade(_alembic_config(settings), "head")


async def _truncate(database: Database) -> None:
    names = ", ".join(table.name for table in metadata.sorted_tables)
    async with database.engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings, application_name="agriguard-pytest-schema")
    health = await database.check_health()
    if health.status != "up":
        await database.dispose()
        pytest.fail(f"Test PostgreSQL is not available ({health.reason}); start the test stack")
    await _truncate(database)
    yield database
    await _truncate(database)
    await database.dispose()


def _sha(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def _merge(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    return defaults | overrides


def make_farm(region_id: int, **kw: Any) -> Farm:
    return Farm(
        **_merge(
            {
                "region_id": region_id,
                "code": "FARM-T1",
                "name": "Vườn test",
                "area_ha": 2.5,
                "status": FarmStatus.ACTIVE,
                "latitude": 20.7,
                "longitude": 105.3,
            },
            kw,
        )
    )


def make_plot(farm_id: int, **kw: Any) -> Plot:
    defaults = {
        "farm_id": farm_id,
        "code": "PLOT-A",
        "name": "Lô A",
        "area_ha": 1.0,
        "planting_year": 2020,
    }
    return Plot(**_merge(defaults, kw))


def make_station(farm_id: int, plot_id: int, **kw: Any) -> Station:
    return Station(
        **_merge(
            {
                "code": "ST-01",
                "name": "Trạm 1",
                "farm_id": farm_id,
                "plot_id": plot_id,
                "device_status": DeviceStatus.ONLINE,
                "latitude": 20.7,
                "longitude": 105.3,
                "installed_at": NOW,
            },
            kw,
        )
    )


def make_session(station_id: int, **kw: Any) -> TrapSession:
    return TrapSession(
        **_merge(
            {
                "code": f"TS-{uuid.uuid4().hex[:8].upper()}",
                "station_id": station_id,
                "started_at": NOW,
                "status": TrapSessionStatus.ACTIVE,
            },
            kw,
        )
    )


def make_image(station_id: int, session_id: int, **kw: Any) -> TrapImage:
    token = uuid.uuid4().hex
    return TrapImage(
        **_merge(
            {
                "station_id": station_id,
                "trap_session_id": session_id,
                "source": ImageSource.UPLOAD,
                "original_filename": "trap.jpg",
                "bucket": "agriguard-originals-test",
                "object_key": f"trap-images/2026/12/{token}.jpg",
                "content_type": "image/jpeg",
                "size_bytes": 123_456,
                "sha256": _sha(token),
                "width": 1920,
                "height": 2560,
                "captured_at": NOW + timedelta(hours=1),
                "captured_at_source": CaptureTimeSource.CLIENT,
                "uploaded_at": NOW + timedelta(hours=2),
            },
            kw,
        )
    )


def make_detection(image_id: int, **kw: Any) -> Detection:
    return Detection(
        **_merge(
            {
                "trap_image_id": image_id,
                "model_version": "v3",
                "model_architecture": "yolo26n",
                "model_sha256": APPROVED_MODEL_SHA256,
                "inference_device": "cpu",
                "image_size": 640,
                "confidence_threshold": 0.25,
                "iou_threshold": 0.7,
                "max_detections": 300,
                "target_class_id": 0,
                "target_class_name": "ray_chong_canh",
                "model_pest_count": 0,
                "model_detection_count": 0,
                "queue_ms": 0.0,
                "inference_ms": 812.5,
                "processed_at": NOW + timedelta(hours=2),
            },
            kw,
        )
    )


def make_box(detection_id: int, **kw: Any) -> DetectionBox:
    return DetectionBox(
        **_merge(
            {
                "detection_id": detection_id,
                "source": BoxSource.MODEL,
                "class_id": 0,
                "class_name": "ray_chong_canh",
                "confidence": 0.9,
                "x1": 10.0,
                "y1": 20.0,
                "x2": 40.0,
                "y2": 60.0,
            },
            kw,
        )
    )


def make_alert(station_id: int, session_id: int, detection_id: int, **kw: Any) -> Alert:
    return Alert(
        **_merge(
            {
                "code": f"CB-2026-{uuid.uuid4().int % 10000:04d}",
                "level": RiskLevel.WARNING,
                "title": "Mật độ rầy tăng",
                "message": "Kiểm tra thực địa.",
                "station_id": station_id,
                "trap_session_id": session_id,
                "detection_id": detection_id,
                "pest_count": 6,
                "threshold_min_count": 5,
                "threshold_label": "5–6 con/bẫy",
            },
            kw,
        )
    )


@dataclass
class Chain:
    region_id: int
    farm_id: int
    plot_id: int
    station_id: int
    session_id: int


async def _add(db: Database, *objects: Any) -> None:
    async with db.session() as session, session.begin():
        session.add_all(objects)


async def _chain(db: Database, suffix: str = "1") -> Chain:
    async with db.session() as session, session.begin():
        region = Region(
            code=f"REG-{suffix}", name="Vùng", province="Phú Thọ", center_lat=20.7, center_lng=105.3
        )
        session.add(region)
        await session.flush()
        farm = make_farm(region.id, code=f"FARM-{suffix}")
        session.add(farm)
        await session.flush()
        plot = make_plot(farm.id)
        session.add(plot)
        await session.flush()
        station = make_station(farm.id, plot.id, code=f"ST-{suffix}")
        session.add(station)
        await session.flush()
        trap = make_session(station.id)
        session.add(trap)
        await session.flush()
        return Chain(region.id, farm.id, plot.id, station.id, trap.id)


async def _image_with_detection(db: Database, chain: Chain, **detection_kw: Any) -> int:
    async with db.session() as session, session.begin():
        image = make_image(chain.station_id, chain.session_id)
        session.add(image)
        await session.flush()
        detection = make_detection(image.id, **detection_kw)
        session.add(detection)
        await session.flush()
        return detection.id


def _constraint_of(exc: IntegrityError) -> str | None:
    cause = exc.orig.__cause__ if exc.orig is not None else None
    name = getattr(cause, "constraint_name", None)
    return name if isinstance(name, str) else None


async def _assert_violation(db: Database, constraint: str, *objects: Any) -> None:
    with pytest.raises(IntegrityError) as info:
        await _add(db, *objects)
    assert _constraint_of(info.value) == constraint


async def _assert_statement_violation(
    db: Database, constraint: str | set[str], statement: Any
) -> None:
    with pytest.raises(IntegrityError) as info:
        async with db.session() as session, session.begin():
            await session.execute(statement)
    allowed = {constraint} if isinstance(constraint, str) else constraint
    assert _constraint_of(info.value) in allowed


# ---------------------------------------------------------------------------
# Schema reflection
# ---------------------------------------------------------------------------


def _reflect(connection: Connection) -> dict[str, dict[str, Any]]:
    inspector = inspect(connection)
    result: dict[str, dict[str, Any]] = {}
    for table in inspector.get_table_names():
        result[table] = {
            "columns": {c["name"]: c for c in inspector.get_columns(table)},
            "fks": {fk["name"]: fk for fk in inspector.get_foreign_keys(table)},
            "checks": {c["name"] for c in inspector.get_check_constraints(table)},
            "uniques": {u["name"] for u in inspector.get_unique_constraints(table)},
            "indexes": {i["name"] for i in inspector.get_indexes(table)},
        }
    return result


async def test_reflected_schema_matches_orm_metadata(db: Database) -> None:
    async with db.engine.connect() as conn:
        reflected = await conn.run_sync(_reflect)
    assert set(metadata.tables) <= set(reflected)
    assert set(reflected) - set(metadata.tables) == {"alembic_version"}
    for table in metadata.sorted_tables:
        live = reflected[table.name]
        assert set(live["columns"]) == {c.name for c in table.columns}, table.name
        for column in table.columns:
            assert live["columns"][column.name]["nullable"] == column.nullable, column.name
        expected_fks = {
            f"fk_{table.name}_{fk.column_keys[0]}_{fk.referred_table.name}": fk.ondelete
            for fk in table.foreign_key_constraints
        }
        assert {
            name: fk["options"].get("ondelete") for name, fk in live["fks"].items()
        } == expected_fks, table.name
        assert all(name.startswith("ck_") for name in live["checks"]), table.name
        assert len(live["checks"]) >= len(
            [c for c in table.constraints if c.__class__.__name__ == "CheckConstraint"]
        )
        assert {i.name for i in table.indexes} <= live["indexes"], table.name


async def test_column_types_identity_and_timestamptz(db: Database) -> None:
    async with db.engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT table_name, column_name, data_type, is_identity, identity_generation"
                    " FROM information_schema.columns WHERE table_schema = 'public'"
                    " AND table_name <> 'alembic_version'"
                )
            )
        ).all()
    types = {(r.table_name, r.column_name): r for r in rows}
    assert not [k for k, r in types.items() if r.data_type == "bytea"]  # AC-21
    assert not [
        k for k, r in types.items() if r.data_type == "timestamp without time zone"
    ]  # AC-17
    for table in metadata.sorted_tables:
        if table.name in {
            "alert_thresholds",
            "app_settings",
            "station_configs",
            "notification_reads",
        }:
            continue
        pk = types[(table.name, "id")]
        assert (pk.data_type, pk.is_identity, pk.identity_generation) == (
            "bigint",
            "YES",
            "ALWAYS",
        ), table.name
    assert types[("trap_images", "captured_at")].data_type == "timestamp with time zone"
    assert types[("detection_boxes", "confidence")].data_type == "double precision"
    assert types[("farms", "varieties")].data_type == "ARRAY"
    assert types[("plots", "boundary")].data_type == "jsonb"


# ---------------------------------------------------------------------------
# Relationships and master data
# ---------------------------------------------------------------------------


async def test_farm_plot_station_session_relationships(db: Database) -> None:
    chain = await _chain(db)
    await _add(db, StationConfig(station_id=chain.station_id, capture_frequency="DAILY"))
    async with db.session() as session:
        station = (
            await session.execute(
                select(Station)
                .where(Station.id == chain.station_id)
                .options(
                    selectinload(Station.plot).selectinload(Plot.farm).selectinload(Farm.region),
                    selectinload(Station.config),
                    selectinload(Station.trap_sessions),
                )
            )
        ).scalar_one()
    assert station.plot.id == chain.plot_id
    assert station.plot.farm.id == chain.farm_id
    assert station.plot.farm.region.id == chain.region_id
    assert station.config is not None
    assert station.config.capture_frequency == CaptureFrequency.DAILY
    assert station.config.capture_times == []
    assert [s.id for s in station.trap_sessions] == [chain.session_id]
    assert station.sync_status == "NEVER"


async def test_codes_are_unique_and_plot_codes_unique_per_farm(db: Database) -> None:
    chain = await _chain(db)
    await _assert_violation(db, "uq_farms_code", make_farm(chain.region_id, code="FARM-1"))
    await _assert_violation(db, "uq_plots_farm_id_code", make_plot(chain.farm_id, code="PLOT-A"))
    await _assert_violation(db, "ck_farms_code_format", make_farm(chain.region_id, code="farm 2"))
    other = await _chain(db, suffix="2")
    async with db.session() as session:
        codes = (await session.execute(select(Plot.code).order_by(Plot.id))).scalars().all()
    assert codes == ["PLOT-A", "PLOT-A"]  # same plot code in two farms is allowed
    assert other.plot_id != chain.plot_id


async def test_station_plot_must_belong_to_station_farm(db: Database) -> None:
    first = await _chain(db)
    second = await _chain(db, suffix="2")
    await _assert_violation(
        db,
        "fk_stations_plot_id_plots",
        make_station(first.farm_id, second.plot_id, code="ST-X"),
    )


async def test_one_active_trap_session_per_station(db: Database) -> None:
    chain = await _chain(db)
    await _assert_violation(
        db, "uq_trap_sessions_one_active_per_station", make_session(chain.station_id)
    )
    closed = make_session(
        chain.station_id,
        status=TrapSessionStatus.CLOSED,
        started_at=NOW - timedelta(days=10),
        ended_at=NOW,
    )
    await _add(db, closed)


async def test_trap_session_status_matches_end_time(db: Database) -> None:
    chain = await _chain(db)
    await _assert_violation(
        db,
        "ck_trap_sessions_status_matches_ended_at",
        make_session(chain.station_id, status=TrapSessionStatus.CLOSED),
    )
    await _assert_violation(
        db,
        "ck_trap_sessions_ended_after_started",
        make_session(
            chain.station_id,
            status=TrapSessionStatus.CLOSED,
            started_at=NOW,
            ended_at=NOW - timedelta(days=1),
        ),
    )


# ---------------------------------------------------------------------------
# Trap images, detections, boxes
# ---------------------------------------------------------------------------


async def test_image_session_must_belong_to_same_station(db: Database) -> None:
    first = await _chain(db)
    second = await _chain(db, suffix="2")
    await _assert_violation(
        db,
        "fk_trap_images_trap_session_id_trap_sessions",
        make_image(first.station_id, second.session_id),
    )


async def test_same_photo_cannot_be_stored_twice_in_a_trap_session(db: Database) -> None:
    # OD-12: duplicates are checked per trap session (trap_session_id is NOT NULL).
    first = await _chain(db)
    second = await _chain(db, suffix="2")
    digest = _sha("same-photo")
    await _add(db, make_image(first.station_id, first.session_id, sha256=digest))
    await _assert_violation(
        db,
        "uq_trap_images_trap_session_id_sha256",
        make_image(first.station_id, first.session_id, sha256=digest),
    )
    # Same photo in another station's session, and in a later session of the same station.
    await _add(db, make_image(second.station_id, second.session_id, sha256=digest))
    async with db.session() as session, session.begin():
        current = await session.get(TrapSession, first.session_id)
        assert current is not None
        current.status = TrapSessionStatus.CLOSED
        current.ended_at = NOW + timedelta(days=1)
        await session.flush()
        later = make_session(first.station_id, started_at=NOW + timedelta(days=1, hours=1))
        session.add(later)
        await session.flush()
        session.add(make_image(first.station_id, later.id, sha256=digest))


async def test_demo_observation_identity_is_station_moment_and_photo(db: Database) -> None:
    # BE-10A.1: a DEMO observation may reuse a photo of the same trap session at another
    # moment, never twice at the same moment of one station; normal rows stay per session.
    first = await _chain(db)
    second = await _chain(db, suffix="2")
    digest = _sha("demo-photo")
    demo = CaptureTimeSource.DEMO_OBSERVATION
    moment = NOW + timedelta(hours=3)
    await _add(db, make_image(first.station_id, first.session_id, sha256=digest))
    await _add(
        db,
        make_image(
            first.station_id,
            first.session_id,
            sha256=digest,
            captured_at_source=demo,
            captured_at=moment,
        ),
        make_image(
            first.station_id,
            first.session_id,
            sha256=digest,
            captured_at_source=demo,
            captured_at=moment + timedelta(minutes=1),
        ),
        make_image(
            second.station_id,
            second.session_id,
            sha256=digest,
            captured_at_source=demo,
            captured_at=moment,
        ),
    )
    await _assert_violation(
        db,
        "uq_trap_images_demo_observation",
        make_image(
            first.station_id,
            first.session_id,
            sha256=digest,
            captured_at_source=demo,
            captured_at=moment,
        ),
    )
    await _assert_violation(
        db,
        "uq_trap_images_trap_session_id_sha256",
        make_image(first.station_id, first.session_id, sha256=digest),
    )


async def test_demo_historical_session_is_always_closed(db: Database) -> None:
    chain = await _chain(db)
    await _add(
        db,
        make_session(
            chain.station_id,
            started_at=NOW - timedelta(days=3),
            ended_at=NOW - timedelta(days=2),
            status=TrapSessionStatus.CLOSED,
            origin=TrapSessionOrigin.DEMO_HISTORICAL,
        ),
    )
    async with db.session() as session:
        origin = await session.scalar(
            select(TrapSession.origin).where(TrapSession.id == chain.session_id)
        )
    assert origin is TrapSessionOrigin.FIELD  # server default for existing/normal rows
    await _assert_violation(
        db,
        "ck_trap_sessions_demo_historical_closed",
        make_session(
            chain.station_id,
            started_at=NOW - timedelta(days=5),
            origin=TrapSessionOrigin.DEMO_HISTORICAL,
            status=TrapSessionStatus.ACTIVE,
        ),
    )


async def test_notification_read_state_is_per_demo_account(db: Database) -> None:
    # OD-09: one row per (notification, account); rows go with their notification.
    async with db.session() as session, session.begin():
        note = Notification(kind=NotificationKind.SYSTEM, title="t", message="m")
        session.add(note)
        await session.flush()
        session.add_all(
            [
                NotificationRead(notification_id=note.id, actor_id="usr_admin"),
                NotificationRead(notification_id=note.id, actor_id="usr_farmer"),
            ]
        )
        note_id = note.id
    await _assert_violation(
        db, "pk_notification_reads", NotificationRead(notification_id=note_id, actor_id="usr_admin")
    )
    async with db.session() as session, session.begin():
        await session.execute(delete(Notification).where(Notification.id == note_id))
    async with db.session() as session:
        remaining = await session.scalar(select(func.count()).select_from(NotificationRead))
    assert remaining == 0


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"content_type": "image/gif"}, "ck_trap_images_content_type_supported"),
        ({"size_bytes": 0}, "ck_trap_images_size_positive"),
        ({"sha256": "XYZ"}, "ck_trap_images_sha256_format"),
        ({"width": 0}, "ck_trap_images_dimensions_positive"),
    ],
)
async def test_image_metadata_constraints(
    db: Database, overrides: dict[str, Any], constraint: str
) -> None:
    chain = await _chain(db)
    image = make_image(chain.station_id, chain.session_id)
    await _add(db, image)
    statement = update(TrapImage).where(TrapImage.id == image.id).values(**overrides)
    await _assert_statement_violation(db, constraint, statement)


@pytest.mark.parametrize(
    ("table", "column", "constraint"),
    [
        ("trap_images", "source", "ck_trap_images_source"),
        ("detections", "verification_status", "ck_detections_verification_status"),
        ("stations", "device_status", "ck_stations_device_status"),
    ],
)
async def test_enum_check_constraints_reject_unknown_values(
    db: Database, table: str, column: str, constraint: str
) -> None:
    """The ORM validates enums too; raw SQL proves the database CHECK itself."""
    chain = await _chain(db)
    await _image_with_detection(db, chain)
    statement = text(f"UPDATE {table} SET {column} = 'UNKNOWN_VALUE'")
    await _assert_statement_violation(db, constraint, statement)


async def test_detection_rows_store_an_inference_result(db: Database) -> None:
    """AC-19: an engine InferenceResult maps onto detections + detection_boxes."""
    result = InferenceResult.model_validate(
        {
            "modelVersion": "v3",
            "imageWidth": 1920,
            "imageHeight": 2560,
            "targetClassId": 0,
            "targetClassName": "ray_chong_canh",
            "confidenceThreshold": 0.25,
            "pestCount": 2,
            "detectionCount": 2,
            "detections": [
                {
                    "classId": 0,
                    "className": "ray_chong_canh",
                    "confidence": 0.91,
                    "boundingBox": {"x1": 100.25, "y1": 200.5, "x2": 130.75, "y2": 241.0},
                },
                {
                    "classId": 0,
                    "className": "ray_chong_canh",
                    "confidence": 0.25,
                    "boundingBox": {"x1": 0.0, "y1": 0.0, "x2": 1920.0, "y2": 2560.0},
                },
            ],
            "timing": {"queueMs": 1.5, "inferenceMs": 845.25},
        }
    )
    chain = await _chain(db)
    async with db.session() as session, session.begin():
        image = make_image(
            chain.station_id,
            chain.session_id,
            width=result.image_width,
            height=result.image_height,
        )
        session.add(image)
        await session.flush()
        detection = make_detection(
            image.id,
            model_version=result.model_version,
            target_class_id=result.target_class_id,
            target_class_name=result.target_class_name,
            confidence_threshold=result.confidence_threshold,
            model_pest_count=result.pest_count,
            model_detection_count=result.detection_count,
            queue_ms=result.timing.queue_ms,
            inference_ms=result.timing.inference_ms,
            annotated_bucket="agriguard-detections-test",
            annotated_object_key="annotated/2026/12/abc.jpg",
        )
        session.add(detection)
        await session.flush()
        session.add_all(
            make_box(
                detection.id,
                class_id=item.class_id,
                class_name=item.class_name,
                confidence=item.confidence,
                x1=item.bounding_box.x1,
                y1=item.bounding_box.y1,
                x2=item.bounding_box.x2,
                y2=item.bounding_box.y2,
            )
            for item in result.detections
        )
        detection_id = detection.id
    async with db.session() as session:
        stored = (
            await session.execute(
                select(Detection)
                .where(Detection.id == detection_id)
                .options(selectinload(Detection.boxes), selectinload(Detection.trap_image))
            )
        ).scalar_one()
    assert stored.verification_status == VerificationStatus.PENDING
    assert stored.model_pest_count == result.pest_count
    assert stored.trap_image.width == result.image_width
    boxes = sorted(stored.boxes, key=lambda b: b.id)
    assert [(b.x1, b.y1, b.x2, b.y2) for b in boxes] == [
        (d.bounding_box.x1, d.bounding_box.y1, d.bounding_box.x2, d.bounding_box.y2)
        for d in result.detections
    ]
    assert [b.confidence for b in boxes] == [d.confidence for d in result.detections]
    assert all(b.rejected is False and b.source == BoxSource.MODEL for b in boxes)


async def test_zero_detections_is_a_valid_result(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(db, chain)
    async with db.session() as session:
        stored = await session.get(Detection, detection_id)
    assert stored is not None
    assert (stored.model_pest_count, stored.model_detection_count) == (0, 0)


async def test_one_detection_per_image(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(db, chain)
    async with db.session() as session:
        stored = await session.get(Detection, detection_id)
    assert stored is not None
    await _assert_violation(db, "uq_detections_trap_image_id", make_detection(stored.trap_image_id))


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"model_pest_count": -1}, "ck_detections_model_pest_count_non_negative"),
        (
            {"model_pest_count": 3, "model_detection_count": 2},
            "ck_detections_detection_count_covers_pests",
        ),
        ({"confidence_threshold": 1.5}, "ck_detections_confidence_threshold_range"),
        ({"model_sha256": "abc"}, "ck_detections_model_sha256_format"),
        ({"inference_ms": -1.0}, "ck_detections_timings_non_negative"),
        (
            {"annotated_bucket": "agriguard-detections-test"},
            "ck_detections_annotated_reference_complete",
        ),
    ],
)
async def test_detection_count_and_threshold_constraints(
    db: Database, overrides: dict[str, Any], constraint: str
) -> None:
    chain = await _chain(db)
    async with db.session() as session, session.begin():
        image = make_image(chain.station_id, chain.session_id)
        session.add(image)
        await session.flush()
        image_id = image.id
    await _assert_violation(db, constraint, make_detection(image_id, **overrides))


async def test_verification_fields_match_status(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(
        db, chain, model_pest_count=4, model_detection_count=4
    )
    base = update(Detection).where(Detection.id == detection_id)
    await _assert_statement_violation(
        db,
        "ck_detections_verified_at_matches_status",
        base.values(verification_status=VerificationStatus.VERIFIED, verified_count=4),
    )
    await _assert_statement_violation(
        db,
        "ck_detections_verified_count_matches_status",
        base.values(verification_status=VerificationStatus.VERIFIED, verified_at=NOW),
    )
    await _assert_statement_violation(
        db,
        "ck_detections_verified_count_non_negative",
        base.values(
            verification_status=VerificationStatus.ADJUSTED, verified_at=NOW, verified_count=-1
        ),
    )
    async with db.session() as session, session.begin():
        await session.execute(
            base.values(
                verification_status=VerificationStatus.ADJUSTED,
                verified_at=NOW,
                verified_by="technician",
                verified_count=3,
            )
        )
        await session.execute(
            update(Detection)
            .where(Detection.id == detection_id)
            .values(note="Loại 1 côn trùng nhận nhầm")
        )
    async with db.session() as session:
        stored = await session.get(Detection, detection_id)
    assert stored is not None
    assert (stored.verification_status, stored.verified_count) == ("ADJUSTED", 3)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"confidence": 1.5}, "ck_detection_boxes_confidence_matches_source"),
        ({"confidence": -0.1}, "ck_detection_boxes_confidence_matches_source"),
        ({"confidence": None}, "ck_detection_boxes_confidence_matches_source"),
        (
            {"source": BoxSource.MANUAL, "confidence": 1.0},
            "ck_detection_boxes_confidence_matches_source",
        ),
        ({"x1": -1.0}, "ck_detection_boxes_origin_non_negative"),
        ({"x2": 10.0}, "ck_detection_boxes_box_positive_size"),
        ({"y2": 5.0}, "ck_detection_boxes_box_positive_size"),
    ],
)
async def test_invalid_boxes_are_rejected(
    db: Database, overrides: dict[str, Any], constraint: str
) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(db, chain)
    await _assert_violation(db, constraint, make_box(detection_id, **overrides))


async def test_manual_box_without_confidence_is_accepted(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(db, chain)
    await _add(db, make_box(detection_id, source=BoxSource.MANUAL, confidence=None))


async def test_counting_semantics_query(db: Database) -> None:
    """AC-10: trap count per observation and new count inside one trap session."""
    chain = await _chain(db)
    ids = []
    plan = [
        (2, None, VerificationStatus.PENDING),
        (6, 5, VerificationStatus.ADJUSTED),
        (9, None, VerificationStatus.REJECTED),
        (4, 4, VerificationStatus.VERIFIED),
    ]
    for hours, (model, verified, status) in enumerate(plan, start=1):
        async with db.session() as session, session.begin():
            image = make_image(
                chain.station_id, chain.session_id, captured_at=NOW + timedelta(hours=hours)
            )
            session.add(image)
            await session.flush()
            detection = make_detection(
                image.id,
                model_pest_count=model,
                model_detection_count=model,
                verification_status=status,
                verified_count=verified,
                verified_at=None if status == VerificationStatus.PENDING else NOW,
            )
            session.add(detection)
            await session.flush()
            ids.append(detection.id)
    async with db.engine.connect() as conn:
        rows = (await conn.execute(text(OBSERVATIONS_SQL))).all()
    assert [(r.id, r.trap_count, r.new_count) for r in rows] == [
        (ids[0], 2, 2),  # first observation of the session: everything is new
        (ids[1], 5, 3),  # human-verified count replaces the model count
        (ids[3], 4, None),  # count went down: new pests cannot be determined
    ]


# ---------------------------------------------------------------------------
# Alerts, journals, attachments, settings
# ---------------------------------------------------------------------------


async def test_alert_constraints(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(
        db, chain, model_pest_count=6, model_detection_count=6
    )
    alert = make_alert(chain.station_id, chain.session_id, detection_id, code="CB-2026-0001")
    await _add(db, alert)
    await _assert_violation(
        db,
        "uq_alerts_detection_id",
        make_alert(chain.station_id, chain.session_id, detection_id),
    )
    base = update(Alert).where(Alert.id == alert.id)
    await _assert_statement_violation(
        db,
        "ck_alerts_resolved_at_matches_status",
        base.values(status=AlertStatus.RESOLVED, resolution_note="Đã xử lý"),
    )
    await _assert_statement_violation(
        db,
        "ck_alerts_resolution_note_required",
        base.values(status=AlertStatus.RESOLVED, resolved_at=NOW, resolution_note="  "),
    )
    await _assert_statement_violation(
        db, "ck_alerts_count_reaches_threshold", base.values(pest_count=1)
    )
    async with db.session() as session, session.begin():
        await session.execute(
            base.values(status=AlertStatus.RESOLVED, resolved_at=NOW, resolution_note="Đã xử lý")
        )


async def test_alert_session_must_belong_to_station(db: Database) -> None:
    first = await _chain(db)
    second = await _chain(db, suffix="2")
    detection_id = await _image_with_detection(
        db, first, model_pest_count=6, model_detection_count=6
    )
    await _assert_violation(
        db,
        "fk_alerts_trap_session_id_trap_sessions",
        make_alert(first.station_id, second.session_id, detection_id),
    )


def _journal(chain: Chain, **kw: Any) -> Journal:
    return Journal(
        **_merge(
            {
                "code": f"NK-{uuid.uuid4().hex[:6].upper()}",
                "title": "Kiểm tra vườn",
                "type": JournalType.FIELD_INSPECTION,
                "farm_id": chain.farm_id,
                "performed_at": NOW,
                "performed_by": "Nguyễn Văn A",
                "created_by": "farmer",
                "outcome": JournalOutcome.COMPLETED,
            },
            kw,
        )
    )


async def test_journal_scope_and_trap_replacement_constraints(db: Database) -> None:
    first = await _chain(db)
    second = await _chain(db, suffix="2")
    await _add(db, _journal(first, plot_id=first.plot_id, station_id=first.station_id))
    await _assert_violation(
        db, "fk_journals_plot_id_plots", _journal(first, plot_id=second.plot_id)
    )
    await _assert_violation(
        db, "fk_journals_station_id_stations", _journal(first, station_id=second.station_id)
    )
    await _assert_violation(
        db,
        "ck_journals_trap_session_matches_type",
        _journal(first, type=JournalType.TRAP_REPLACEMENT, station_id=first.station_id),
    )
    await _assert_violation(
        db,
        "fk_journals_trap_session_id_trap_sessions",
        _journal(
            first,
            type=JournalType.TRAP_REPLACEMENT,
            station_id=first.station_id,
            trap_session_id=second.session_id,
        ),
    )
    await _add(
        db,
        _journal(
            first,
            type=JournalType.TRAP_REPLACEMENT,
            station_id=first.station_id,
            trap_session_id=first.session_id,
        ),
    )


def _attachment(**kw: Any) -> Attachment:
    token = uuid.uuid4().hex
    return Attachment(
        **_merge(
            {
                "original_filename": "evidence.jpg",
                "bucket": "agriguard-originals-test",
                "object_key": f"attachments/2026/12/{token}.jpg",
                "content_type": "image/jpeg",
                "size_bytes": 2048,
                "sha256": _sha(token),
                "uploaded_by": "technician",
            },
            kw,
        )
    )


async def test_attachment_has_exactly_one_owner(db: Database) -> None:
    chain = await _chain(db)
    journal = _journal(chain)
    await _add(db, journal)
    await _assert_violation(db, "ck_attachments_exactly_one_owner", _attachment())
    detection_id = await _image_with_detection(
        db, chain, model_pest_count=6, model_detection_count=6
    )
    alert = make_alert(chain.station_id, chain.session_id, detection_id)
    await _add(db, alert)
    await _assert_violation(
        db,
        "ck_attachments_exactly_one_owner",
        _attachment(journal_id=journal.id, alert_id=alert.id),
    )
    await _add(db, _attachment(journal_id=journal.id), _attachment(alert_id=alert.id))


async def test_settings_rows(db: Database) -> None:
    def settings_row(row_id: int) -> AppSettings:
        return AppSettings(
            id=row_id,
            notify_in_app=True,
            notify_email_simulated=False,
            notify_sms_simulated=False,
            min_alert_level=RiskLevel.WATCH,
            daily_digest=False,
            digest_time=datetime(2026, 1, 1, 18, 0).time(),
            default_capture_times=[datetime(2026, 1, 1, 7, 0).time()],
            default_capture_frequency=CaptureFrequency.DAILY,
            trap_replacement_days=10,
            sync_reminder_hours=24,
            updated_at=NOW,
        )

    await _add(db, settings_row(1))
    await _assert_violation(db, "ck_app_settings_single_row", settings_row(2))
    await _assert_violation(
        db,
        "ck_alert_thresholds_normal_starts_at_zero",
        AlertThreshold(level=RiskLevel.NORMAL, label="Bình thường", min_count=1, updated_at=NOW),
    )
    await _add(
        db,
        AlertThreshold(level=RiskLevel.NORMAL, label="Bình thường", min_count=0, updated_at=NOW),
    )
    async with db.session() as session:
        assert await session.get(AppSettings, 1) is not None


# ---------------------------------------------------------------------------
# Delete behavior
# ---------------------------------------------------------------------------


async def test_monitoring_history_blocks_deletes(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(
        db, chain, model_pest_count=6, model_detection_count=6
    )
    await _add(db, make_alert(chain.station_id, chain.session_id, detection_id))
    await _assert_statement_violation(
        db,
        # Whichever RESTRICT foreign key PostgreSQL checks first blocks the delete.
        {"fk_trap_images_station_id_stations", "fk_trap_sessions_station_id_stations"},
        delete(Station).where(Station.id == chain.station_id),
    )
    await _assert_statement_violation(
        db,
        "fk_alerts_detection_id_detections",
        delete(Detection).where(Detection.id == detection_id),
    )
    await _assert_statement_violation(
        db, "fk_plots_farm_id_farms", delete(Farm).where(Farm.id == chain.farm_id)
    )
    await _assert_statement_violation(
        db,
        "fk_trap_images_trap_session_id_trap_sessions",
        delete(TrapSession).where(TrapSession.id == chain.session_id),
    )


async def test_discarding_a_draft_detection_removes_its_boxes(db: Database) -> None:
    chain = await _chain(db)
    detection_id = await _image_with_detection(
        db, chain, model_pest_count=1, model_detection_count=1
    )
    await _add(db, make_box(detection_id))
    async with db.session() as session:
        draft = await session.get(Detection, detection_id)
    assert draft is not None
    image_id = draft.trap_image_id
    await _assert_statement_violation(
        db,
        "fk_detections_trap_image_id_trap_images",
        delete(TrapImage).where(TrapImage.id == image_id),
    )
    async with db.session() as session, session.begin():
        await session.execute(delete(Detection).where(Detection.id == detection_id))
        await session.execute(delete(TrapImage).where(TrapImage.id == image_id))
    async with db.engine.connect() as conn:
        remaining = (await conn.execute(text("SELECT count(*) FROM detection_boxes"))).scalar_one()
    assert remaining == 0


async def test_station_without_history_deletes_config_and_detaches_activity(
    db: Database,
) -> None:
    chain = await _chain(db)
    async with db.session() as session, session.begin():
        station = make_station(chain.farm_id, chain.plot_id, code="ST-NEW")
        session.add(station)
        await session.flush()
        session.add(StationConfig(station_id=station.id, capture_frequency="DAILY"))
        session.add(
            Activity(
                kind=ActivityKind.SYSTEM,
                title="Thêm trạm",
                farm_id=chain.farm_id,
                station_id=station.id,
                actor_name="Quản trị viên",
            )
        )
        station_id = station.id
    async with db.session() as session, session.begin():
        await session.execute(delete(Station).where(Station.id == station_id))
    async with db.engine.connect() as conn:
        configs = (
            await conn.execute(
                text("SELECT count(*) FROM station_configs WHERE station_id = :s"),
                {"s": station_id},
            )
        ).scalar_one()
        activity_station = (
            await conn.execute(text("SELECT station_id FROM activities"))
        ).scalar_one()
    assert configs == 0
    assert activity_station is None


async def test_deleting_a_journal_removes_its_attachment_rows(db: Database) -> None:
    chain = await _chain(db)
    journal = _journal(chain)
    await _add(db, journal)
    await _add(db, _attachment(journal_id=journal.id))
    async with db.session() as session, session.begin():
        await session.execute(delete(Journal).where(Journal.id == journal.id))
    async with db.engine.connect() as conn:
        count = (await conn.execute(text("SELECT count(*) FROM attachments"))).scalar_one()
    assert count == 0


# ---------------------------------------------------------------------------
# Transactions and time
# ---------------------------------------------------------------------------


async def test_transaction_commit_and_rollback(db: Database) -> None:
    chain = await _chain(db)
    with pytest.raises(RuntimeError):
        async with db.session() as session, session.begin():
            session.add(make_image(chain.station_id, chain.session_id))
            await session.flush()
            raise RuntimeError("inference failed after the metadata insert")
    async with db.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM trap_images"))).scalar_one() == 0
    await _image_with_detection(db, chain)
    async with db.engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM trap_images"))).scalar_one() == 1
        assert (await conn.execute(text("SELECT count(*) FROM detections"))).scalar_one() == 1


async def test_timestamps_are_stored_and_returned_in_utc(db: Database) -> None:
    chain = await _chain(db)
    local = datetime(2026, 12, 18, 7, 0, tzinfo=HCM)
    async with db.session() as session, session.begin():
        image = make_image(chain.station_id, chain.session_id, captured_at=local)
        session.add(image)
        await session.flush()
        image_id = image.id
    async with db.session() as session:
        stored = await session.get(TrapImage, image_id)
    assert stored is not None
    assert stored.captured_at == datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    assert stored.captured_at.utcoffset() == timedelta(0)
    assert stored.created_at.tzinfo is not None
    assert stored.captured_at.astimezone(HCM).hour == 7


# ---------------------------------------------------------------------------
# Migrations (sync: Alembic's env.py runs its own event loop)
# ---------------------------------------------------------------------------


async def _table_names(settings: Settings) -> set[str]:
    database = Database(settings)
    try:
        async with database.engine.connect() as conn:
            rows = await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return {str(r[0]) for r in rows}
    finally:
        await database.dispose()


async def _admin(settings: Settings, statement: str) -> None:
    database = Database(settings)
    try:
        async with database.engine.connect() as conn:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text(statement))
    finally:
        await database.dispose()


def test_fresh_database_upgrades_to_head(settings: Settings) -> None:
    name = f"agriguard_test_fresh_{uuid.uuid4().hex[:8]}"
    asyncio.run(_admin(settings, f'CREATE DATABASE "{name}"'))
    fresh = settings.model_copy(update={"DB_NAME": name})
    try:
        assert asyncio.run(_table_names(fresh)) == set()
        config = _alembic_config(fresh)
        command.upgrade(config, "head")
        assert asyncio.run(_table_names(fresh)) == set(metadata.tables) | {"alembic_version"}
        command.check(config)
    finally:
        asyncio.run(_admin(settings, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def test_baseline_downgrade_and_reupgrade(settings: Settings) -> None:
    config = _alembic_config(settings)
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head != BASELINE
    command.downgrade(config, BASELINE)
    assert asyncio.run(_table_names(settings)) == {"alembic_version"}
    command.upgrade(config, "head")
    assert asyncio.run(_table_names(settings)) == set(metadata.tables) | {"alembic_version"}
    command.check(config)


def test_business_migration_follows_baseline() -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    revisions = list(script.walk_revisions())
    assert [r.revision for r in revisions][-1] == BASELINE
    baseline = script.get_revision(BASELINE)
    assert baseline is not None and baseline.down_revision is None
    # Linear history: baseline -> business schema (BE-05) -> OD-09/OD-12 (BE-06)
    # -> historical demo observations (BE-10A.1).
    assert [r.revision for r in reversed(revisions)] == [
        BASELINE,
        BUSINESS,
        CORRECTIVE,
        HISTORICAL,
    ]
    assert script.get_current_head() == HISTORICAL
    for revision in revisions[:-1]:
        assert revision.down_revision is not None and not revision.branch_labels
