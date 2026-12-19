"""REAL_POSTGRESQL_INTEGRATION: BE-06 master data API and demo seed.

The FastAPI app runs in-process (TestClient) against the PostgreSQL of the
agriguard-test stack (``tests.support.real_settings``, schema at Alembic head).
Business tables are truncated before and after every test. Demo account
passwords come from ``.env.test`` and are never printed.
Fails (not skips) when the database is unavailable.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from configs.database import Database
from configs.exceptions import AppException, ConflictException
from configs.settings import PROJECT_ROOT, Settings
from scripts.seed_demo import SEEDED_TABLES, SeedRefused, seed_demo
from src.core.security import CurrentUser, Permission, RoleCode
from src.db.models import (
    Activity,
    AlertThreshold,
    MaintenanceRecord,
    Station,
    StationConfig,
    TrapSession,
    metadata,
)
from src.db.models.enums import (
    DeviceStatus,
    MaintenanceResult,
    MaintenanceType,
    SyncStatus,
    TrapSessionStatus,
)
from src.main import create_app
from src.modules.stations.schemas import StationCreateRequest, TrapSessionCreateRequest
from src.modules.stations.service import StationService
from tests.support import load_test_env, real_settings

pytestmark = pytest.mark.real_postgresql

AI_TABLES = ("trap_images", "detections", "detection_boxes", "alerts", "alert_events")
TECHNICIAN = CurrentUser(
    id="usr_technician",
    role=RoleCode.TECHNICIAN,
    permissions=frozenset({Permission.STATION_WRITE}),
    full_name="Kỹ thuật viên",
)


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def settings() -> Settings:
    values = real_settings()
    assert values.DEMO_AUTH_ENABLED, "the test stack must enable demo authentication"
    return values


@pytest.fixture(scope="module", autouse=True)
def _schema_at_head(settings: Settings) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["settings"] = settings
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")


async def _truncate(settings: Settings) -> None:
    database = Database(settings, application_name="agriguard-pytest-api")
    try:
        health = await database.check_health()
        if health.status != "up":
            pytest.fail(f"Test PostgreSQL is not available ({health.reason}); start the test stack")
        names = ", ".join(table.name for table in metadata.sorted_tables)
        async with database.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    finally:
        await database.dispose()


async def _seed(settings: Settings, now: datetime | None = None) -> Any:
    database = Database(settings, application_name="agriguard-pytest-seed")
    try:
        return await seed_demo(database, settings, now=now or datetime.now(UTC))
    finally:
        await database.dispose()


async def _count(settings: Settings, table: str) -> int:
    database = Database(settings, application_name="agriguard-pytest-count")
    try:
        async with database.session() as session:
            return int(
                await session.scalar(select(func.count()).select_from(metadata.tables[table])) or 0
            )
    finally:
        await database.dispose()


@pytest.fixture
def clean(settings: Settings) -> Iterator[None]:
    asyncio.run(_truncate(settings))
    yield
    asyncio.run(_truncate(settings))


@pytest.fixture
def client(settings: Settings, clean: None) -> Iterator[TestClient]:
    with TestClient(create_app(settings), raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    await _truncate(settings)
    db = Database(settings, application_name="agriguard-pytest-service")
    yield db
    await db.dispose()
    await _truncate(settings)


def headers_for(client: TestClient, role: str) -> dict[str, str]:
    env = load_test_env()
    response = client.post(
        "/api/v1/auth/login",
        json={"identifier": role.lower(), "password": env[f"DEMO_{role}_PASSWORD"]},
    )
    assert response.status_code == 200, response.json().get("error")
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


@pytest.fixture
def admin(client: TestClient) -> dict[str, str]:
    return headers_for(client, "ADMIN")


@pytest.fixture
def technician(client: TestClient) -> dict[str, str]:
    return headers_for(client, "TECHNICIAN")


@pytest.fixture
def farmer(client: TestClient) -> dict[str, str]:
    return headers_for(client, "FARMER")


@pytest.fixture
def seeded(client: TestClient, settings: Settings) -> dict[str, Any]:
    asyncio.run(_seed(settings, datetime.now(UTC) - timedelta(days=2)))
    headers = headers_for(client, "ADMIN")
    farm = client.get("/api/v1/farms", headers=headers).json()[0]["farm"]
    plots = client.get("/api/v1/plots", params={"farmId": farm["id"]}, headers=headers).json()
    stations = client.get("/api/v1/stations", headers=headers).json()
    return {
        "farm": farm,
        "plots": {p["code"]: p for p in plots},
        "stations": {s["station"]["code"]: s for s in stations},
    }


def farm_payload(**overrides: Any) -> dict[str, Any]:
    return {
        "code": "farm-t-01",
        "name": "Vườn thử nghiệm",
        "areaHa": 3.2,
        "crop": "Cam",
        "varieties": ["Cam V2"],
        "ownerName": "Chủ vườn demo",
        "lat": 20.70,
        "lng": 105.33,
        **overrides,
    }


def station_payload(farm_id: str, plot_id: str, **overrides: Any) -> dict[str, Any]:
    return {
        "code": "CP-09",
        "name": "Trạm thử nghiệm",
        "farmId": farm_id,
        "plotId": plot_id,
        "deviceStatus": "OFFLINE",
        "lat": 20.7046,
        "lng": 105.3280,
        "deviceCode": "AGT-TEST-009",
        **overrides,
    }


def error_code(response: Any) -> str:
    code: str = response.json()["error"]["code"]
    return code


# --------------------------------------------------------------------------- seed
def test_seed_creates_demo_master_data_once(client: TestClient, settings: Settings) -> None:
    first = asyncio.run(_seed(settings))
    assert first.created == {
        "regions": 1,
        "farms": 1,
        "plots": 2,
        "stations": 2,
        "station_configs": 2,
        "trap_sessions": 2,
        "alert_thresholds": 4,
        "app_settings": 1,
    }
    assert all(first.before[name] == 0 for name in SEEDED_TABLES)
    second = asyncio.run(_seed(settings))
    assert all(count == 0 for count in second.created.values())
    assert second.after == first.after
    for table in AI_TABLES:
        assert asyncio.run(_count(settings, table)) == 0  # no fake detections or alerts

    headers = headers_for(client, "FARMER")
    stations = client.get("/api/v1/stations", headers=headers).json()
    assert [s["station"]["code"] for s in stations] == ["CP-01", "CP-02"]
    for snapshot in stations:
        station = snapshot["station"]
        assert station["deviceStatus"] == "OFFLINE" and station["syncStatus"] == "NEVER"
        assert station["batteryPercent"] is None and station["signalLabel"] is None
        assert station["lastSyncAt"] is None and station["pendingImages"] == 0
        assert snapshot["currentSession"]["status"] == "ACTIVE"
        assert snapshot["latestRecord"] is None and snapshot["latestImage"] is None
        assert snapshot["latestCount"] == 0 and snapshot["riskLevel"] == "NORMAL"
        assert snapshot["syncedRecently"] is False
    regions = client.get("/api/v1/regions", headers=headers).json()
    assert [r["code"] for r in regions] == ["REG-CP"]


def test_seed_never_overwrites_user_edits_or_deletes(
    client: TestClient, settings: Settings, seeded: dict[str, Any], admin: dict[str, str]
) -> None:
    farm = seeded["farm"]
    edited = farm_payload(code=farm["code"], name="Tên do người dùng sửa", lat=20.7, lng=105.3)
    assert client.put(f"/api/v1/farms/{farm['id']}", json=edited, headers=admin).status_code == 200
    free_plot = client.post(
        "/api/v1/plots",
        json={
            "farmId": farm["id"],
            "code": "PLOT-X",
            "name": "Lô X",
            "areaHa": 0.5,
            "plantingYear": 2021,
        },
        headers=admin,
    ).json()
    report = asyncio.run(_seed(settings))
    assert all(count == 0 for count in report.created.values())
    after = client.get(f"/api/v1/farms/{farm['id']}", headers=admin).json()["farm"]
    assert after["name"] == "Tên do người dùng sửa"
    assert client.get(f"/api/v1/plots/{free_plot['id']}", headers=admin).status_code == 200


def test_seed_thresholds_are_marked_demo_default(settings: Settings, clean: None) -> None:
    asyncio.run(_seed(settings))

    async def thresholds() -> list[AlertThreshold]:
        database = Database(settings, application_name="agriguard-pytest-thresholds")
        try:
            async with database.session() as session:
                rows = await session.scalars(select(AlertThreshold).order_by("min_count"))
                return list(rows)
        finally:
            await database.dispose()

    rows = asyncio.run(thresholds())
    assert [(r.level, r.min_count) for r in rows] == [
        ("NORMAL", 0),
        ("WATCH", 3),
        ("WARNING", 5),
        ("CRITICAL", 7),
    ]
    assert all("DEMO_DEFAULT" in r.description for r in rows)


def test_seed_is_refused_in_production(settings: Settings, clean: None) -> None:
    production = settings.model_copy(update={"APP_ENV": "production"})
    with pytest.raises(SeedRefused):
        asyncio.run(_seed(production))
    assert asyncio.run(_count(settings, "farms")) == 0


# --------------------------------------------------------------------------- regions / farms
def test_farm_needs_a_region_from_the_database(client: TestClient, admin: dict[str, str]) -> None:
    assert client.get("/api/v1/regions", headers=admin).json() == []
    response = client.post("/api/v1/farms", json=farm_payload(), headers=admin)
    assert response.status_code == 422
    assert error_code(response) == "REGION_REQUIRED"


def test_farm_crud(client: TestClient, seeded: dict[str, Any], admin: dict[str, str]) -> None:
    created = client.post("/api/v1/farms", json=farm_payload(), headers=admin)
    assert created.status_code == 201, created.text
    farm = created.json()
    assert farm["code"] == "FARM-T-01"  # codes are normalised to upper case
    assert farm["regionId"] == seeded["farm"]["regionId"]
    assert farm["location"] == {"lat": 20.7, "lng": 105.33}
    assert farm["imageRef"].startswith("illustration:")
    assert isinstance(farm["id"], str) and farm["id"].isdigit()

    duplicate = client.post("/api/v1/farms", json=farm_payload(code="FARM-T-01"), headers=admin)
    assert duplicate.status_code == 409
    assert error_code(duplicate) == "FARM_CODE_EXISTS"
    assert set(duplicate.json()["errors"]) == {"code"}

    summary = client.get(f"/api/v1/farms/{farm['id']}", headers=admin).json()
    assert summary == {
        "farm": summary["farm"],
        "plotCount": 0,
        "stationCount": 0,
        "riskLevel": "NORMAL",
        "openAlerts": 0,
        "latestTotalCount": 0,
    }
    search = client.get("/api/v1/farms", params={"search": "cao phong"}, headers=admin).json()
    assert [s["farm"]["code"] for s in search] == ["FARM-CP-001"]
    seeded_summary = next(
        s
        for s in client.get("/api/v1/farms", headers=admin).json()
        if s["farm"]["code"] == "FARM-CP-001"
    )
    assert (seeded_summary["plotCount"], seeded_summary["stationCount"]) == (2, 2)

    updated = client.put(
        f"/api/v1/farms/{farm['id']}",
        json=farm_payload(name="Vườn đổi tên", status="PAUSED"),
        headers=admin,
    )
    assert updated.status_code == 200 and updated.json()["name"] == "Vườn đổi tên"
    inactive = client.get("/api/v1/farms", params={"status": "PAUSED"}, headers=admin).json()
    assert [s["farm"]["id"] for s in inactive] == [farm["id"]]

    image = client.patch(
        f"/api/v1/farms/{farm['id']}/image",
        json={"imageRef": "illustration:orchard-2"},
        headers=admin,
    )
    assert image.status_code == 200 and image.json()["imageRef"] == "illustration:orchard-2"
    bad_image = client.patch(
        f"/api/v1/farms/{farm['id']}/image",
        json={"imageRef": "https://example.test/x.png"},
        headers=admin,
    )
    assert bad_image.status_code == 422

    plot = client.post(
        "/api/v1/plots",
        json={
            "farmId": farm["id"],
            "code": "P1",
            "name": "Lô 1",
            "areaHa": 1,
            "plantingYear": 2020,
        },
        headers=admin,
    ).json()
    assert client.delete(f"/api/v1/farms/{farm['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/v1/farms/{farm['id']}", headers=admin).status_code == 404
    assert client.get(f"/api/v1/plots/{plot['id']}", headers=admin).status_code == 404


def test_farm_with_stations_cannot_be_deleted(
    client: TestClient, seeded: dict[str, Any], admin: dict[str, str]
) -> None:
    response = client.delete(f"/api/v1/farms/{seeded['farm']['id']}", headers=admin)
    assert response.status_code == 409
    assert error_code(response) == "FARM_IN_USE"


@pytest.mark.parametrize("farm_id", ["999999", "abc", "-1", "1.5"])
def test_unknown_or_malformed_farm_id_is_404(
    client: TestClient, admin: dict[str, str], farm_id: str
) -> None:
    response = client.get(f"/api/v1/farms/{farm_id}", headers=admin)
    assert response.status_code == 404
    assert error_code(response) == "FARM_NOT_FOUND"


def test_farm_validation_errors_are_422(
    client: TestClient, seeded: dict[str, Any], admin: dict[str, str]
) -> None:
    for payload in (
        farm_payload(lat=95),
        farm_payload(areaHa=0),
        farm_payload(code="bad code!"),
        farm_payload(regionId="not-an-id"),
        {"name": "Thiếu mã"},
    ):
        response = client.post("/api/v1/farms", json=payload, headers=admin)
        assert response.status_code == 422, payload
    missing_region = client.post("/api/v1/farms", json=farm_payload(regionId="999"), headers=admin)
    assert missing_region.status_code == 422
    assert error_code(missing_region) == "REGION_NOT_FOUND"


# --------------------------------------------------------------------------- plots
def test_plot_crud_and_conflicts(
    client: TestClient, seeded: dict[str, Any], admin: dict[str, str], farmer: dict[str, str]
) -> None:
    farm_id = seeded["farm"]["id"]
    payload = {
        "farmId": farm_id,
        "code": "PLOT-C",
        "name": "Lô C",
        "areaHa": 0.8,
        "variety": "Cam V2",
        "plantingYear": 2022,
        "treeCount": 300,
    }
    created = client.post("/api/v1/plots", json=payload, headers=admin)
    assert created.status_code == 201, created.text
    plot = created.json()
    assert plot["schematic"] is not None and plot["boundary"] == []

    duplicate = client.post("/api/v1/plots", json=payload, headers=admin)
    assert duplicate.status_code == 409 and error_code(duplicate) == "PLOT_CODE_EXISTS"
    other_farm = client.post(
        "/api/v1/farms", json=farm_payload(code="FARM-T-02"), headers=admin
    ).json()
    same_code_elsewhere = client.post(
        "/api/v1/plots", json={**payload, "farmId": other_farm["id"]}, headers=admin
    )
    assert same_code_elsewhere.status_code == 201

    future = client.post(
        "/api/v1/plots",
        json={**payload, "code": "PLOT-F", "plantingYear": datetime.now(UTC).year + 2},
        headers=admin,
    )
    assert future.status_code == 422
    unknown_farm = client.post(
        "/api/v1/plots", json={**payload, "code": "PLOT-U", "farmId": "424242"}, headers=admin
    )
    assert unknown_farm.status_code == 422 and error_code(unknown_farm) == "FARM_NOT_FOUND"

    listed = client.get("/api/v1/plots", params={"farmId": farm_id}, headers=farmer).json()
    assert [p["code"] for p in listed] == ["PLOT-A", "PLOT-B", "PLOT-C"]

    updated = client.put(
        f"/api/v1/plots/{plot['id']}", json={**payload, "name": "Lô C mới"}, headers=admin
    )
    assert updated.status_code == 200 and updated.json()["name"] == "Lô C mới"

    used = client.delete(f"/api/v1/plots/{seeded['plots']['PLOT-A']['id']}", headers=admin)
    assert used.status_code == 409 and error_code(used) == "PLOT_IN_USE"
    move_used = client.put(
        f"/api/v1/plots/{seeded['plots']['PLOT-A']['id']}",
        json={**payload, "code": "PLOT-A", "farmId": other_farm["id"]},
        headers=admin,
    )
    assert move_used.status_code == 409
    assert client.delete(f"/api/v1/plots/{plot['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/v1/plots/{plot['id']}", headers=admin).status_code == 404


# --------------------------------------------------------------------------- stations
def test_station_lifecycle(
    client: TestClient, settings: Settings, seeded: dict[str, Any], technician: dict[str, str]
) -> None:
    farm_id = seeded["farm"]["id"]
    plot_b = seeded["plots"]["PLOT-B"]["id"]
    created = client.post(
        "/api/v1/stations", json=station_payload(farm_id, plot_b), headers=technician
    )
    assert created.status_code == 201, created.text
    station = created.json()
    assert station["syncStatus"] == "NEVER" and station["batteryPercent"] is None
    assert station["currentTrapSessionId"] is not None
    assert station["schematic"] is not None

    config = client.get(f"/api/v1/stations/{station['id']}/configuration", headers=technician)
    assert config.status_code == 200
    assert config.json()["captureTimes"] == ["07:00"]  # default from app_settings
    assert config.json()["deviceCode"] == "AGT-TEST-009"
    assert config.json()["firmwareVersion"] is None

    snapshot = client.get(f"/api/v1/stations/{station['id']}", headers=technician).json()
    assert snapshot["farm"]["id"] == farm_id and snapshot["plot"]["id"] == plot_b
    assert snapshot["currentSession"]["id"] == station["currentTrapSessionId"]

    by_plot = client.get("/api/v1/stations", params={"plotId": plot_b}, headers=technician)
    assert sorted(s["station"]["code"] for s in by_plot.json()) == ["CP-02", "CP-09"]
    search = client.get("/api/v1/stations", params={"search": "thu nghiem"}, headers=technician)
    assert [s["station"]["code"] for s in search.json()] == ["CP-09"]
    maintenance = client.get(
        "/api/v1/stations", params={"deviceStatus": "MAINTENANCE"}, headers=technician
    )
    assert maintenance.json() == []

    updated = client.put(
        f"/api/v1/stations/{station['id']}",
        json=station_payload(
            farm_id,
            plot_b,
            name="Trạm đổi tên",
            deviceStatus="MAINTENANCE",
            captureTimes=["18:00", "06:30"],
        ),
        headers=technician,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["deviceStatus"] == "MAINTENANCE"
    times = client.get(f"/api/v1/stations/{station['id']}/configuration", headers=technician)
    assert times.json()["captureTimes"] == ["06:30", "18:00"]

    activities_before = asyncio.run(_count(settings, "activities"))
    assert activities_before >= 1
    assert client.delete(f"/api/v1/stations/{station['id']}", headers=technician).status_code == 204
    assert client.get(f"/api/v1/stations/{station['id']}", headers=technician).status_code == 404
    assert asyncio.run(_count(settings, "station_configs")) == 2
    assert asyncio.run(_count(settings, "trap_sessions")) == 2


def test_station_rules_and_conflicts(
    client: TestClient, seeded: dict[str, Any], technician: dict[str, str], admin: dict[str, str]
) -> None:
    farm_id = seeded["farm"]["id"]
    plot_a = seeded["plots"]["PLOT-A"]["id"]
    online = client.post(
        "/api/v1/stations",
        json=station_payload(farm_id, plot_a, deviceStatus="ONLINE"),
        headers=technician,
    )
    assert online.status_code == 422 and error_code(online) == "DEVICE_STATUS_NOT_MANUAL"
    duplicate_code = client.post(
        "/api/v1/stations", json=station_payload(farm_id, plot_a, code="cp-01"), headers=technician
    )
    assert duplicate_code.status_code == 409 and error_code(duplicate_code) == "STATION_CODE_EXISTS"
    duplicate_device = client.post(
        "/api/v1/stations",
        json=station_payload(farm_id, plot_a, deviceCode="AGT-CAM-2611-001"),
        headers=technician,
    )
    assert duplicate_device.status_code == 409
    assert error_code(duplicate_device) == "DEVICE_CODE_EXISTS"

    other_farm = client.post(
        "/api/v1/farms", json=farm_payload(code="FARM-T-03"), headers=admin
    ).json()
    cross_farm = client.post(
        "/api/v1/stations", json=station_payload(other_farm["id"], plot_a), headers=technician
    )
    assert cross_farm.status_code == 422 and error_code(cross_farm) == "PLOT_NOT_IN_FARM"
    unknown_plot = client.post(
        "/api/v1/stations", json=station_payload(farm_id, "424242"), headers=technician
    )
    assert unknown_plot.status_code == 422 and error_code(unknown_plot) == "PLOT_NOT_IN_FARM"
    unknown_farm = client.post(
        "/api/v1/stations", json=station_payload("424242", plot_a), headers=technician
    )
    assert unknown_farm.status_code == 422 and error_code(unknown_farm) == "FARM_NOT_FOUND"
    bad_times = client.post(
        "/api/v1/stations",
        json=station_payload(farm_id, plot_a, captureTimes=["25:00"]),
        headers=technician,
    )
    assert bad_times.status_code == 422

    bad_config = client.put(
        f"/api/v1/stations/{seeded['stations']['CP-01']['station']['id']}/configuration",
        json={"captureTimes": [], "captureFrequency": "DAILY", "flashEnabled": True},
        headers=technician,
    )
    assert bad_config.status_code == 422


def test_station_configuration_update(
    client: TestClient, seeded: dict[str, Any], technician: dict[str, str]
) -> None:
    station_id = seeded["stations"]["CP-01"]["station"]["id"]
    response = client.put(
        f"/api/v1/stations/{station_id}/configuration",
        json={
            "deviceCode": "AGT-CAM-2611-001",
            "firmwareVersion": "1.4.2",
            "installPosition": "Giữa lô A",
            "poleHeightM": 1.9,
            "captureTimes": ["07:00", "12:00"],
            "captureFrequency": "TWICE_DAILY",
            "flashEnabled": False,
            "syncMethod": "Thẻ nhớ",
        },
        headers=technician,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["captureTimes"] == ["07:00", "12:00"]
    assert (body["firmwareVersion"], body["poleHeightM"]) == ("1.4.2", 1.9)
    other = seeded["stations"]["CP-02"]["station"]["id"]
    taken = client.put(
        f"/api/v1/stations/{other}/configuration",
        json={
            "deviceCode": "AGT-CAM-2611-001",
            "captureTimes": ["07:00"],
            "captureFrequency": "DAILY",
            "flashEnabled": True,
        },
        headers=technician,
    )
    assert taken.status_code == 409 and error_code(taken) == "DEVICE_CODE_EXISTS"


def test_station_with_history_cannot_be_deleted_or_moved(
    client: TestClient, settings: Settings, seeded: dict[str, Any], admin: dict[str, str]
) -> None:
    station_id = int(seeded["stations"]["CP-01"]["station"]["id"])

    async def add_maintenance() -> None:
        database = Database(settings, application_name="agriguard-pytest-history")
        try:
            async with database.session() as session, session.begin():
                session.add(
                    MaintenanceRecord(
                        station_id=station_id,
                        type=MaintenanceType.INSPECTION,
                        title="Kiểm tra",
                        performed_at=datetime.now(UTC),
                        performed_by="usr_technician",
                        result=MaintenanceResult.OK,
                    )
                )
        finally:
            await database.dispose()

    asyncio.run(add_maintenance())
    deleted = client.delete(f"/api/v1/stations/{station_id}", headers=admin)
    assert deleted.status_code == 409 and error_code(deleted) == "STATION_HAS_HISTORY"
    moved = client.put(
        f"/api/v1/stations/{station_id}",
        json=station_payload(
            seeded["farm"]["id"],
            seeded["plots"]["PLOT-B"]["id"],
            code="CP-01",
            deviceCode="AGT-CAM-2611-001",
        ),
        headers=admin,
    )
    assert moved.status_code == 409 and error_code(moved) == "STATION_HAS_HISTORY"


# --------------------------------------------------------------------------- trap sessions
def test_trap_session_lifecycle(
    client: TestClient, seeded: dict[str, Any], technician: dict[str, str]
) -> None:
    station_id = seeded["stations"]["CP-01"]["station"]["id"]
    first = seeded["stations"]["CP-01"]["currentSession"]
    url = f"/api/v1/stations/{station_id}/trap-sessions"

    future = client.post(
        url,
        json={"startedAt": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
        headers=technician,
    )
    assert future.status_code == 422 and error_code(future) == "INVALID_TRAP_SESSION_TIME"
    before_first = client.post(
        url,
        json={
            "startedAt": (
                datetime.fromisoformat(first["startedAt"]) - timedelta(minutes=1)
            ).isoformat()
        },
        headers=technician,
    )
    assert before_first.status_code == 422
    naive = client.post(url, json={"startedAt": "2026-12-18T07:00:00"}, headers=technician)
    assert naive.status_code == 422

    replaced_at = datetime.now(UTC) - timedelta(days=1)
    second = client.post(
        url,
        json={"startedAt": replaced_at.isoformat(), "trapType": "Bẫy vàng", "note": "Thay bẫy"},
        headers=technician,
    )
    assert second.status_code == 201, second.text
    new = second.json()
    assert new["status"] == "ACTIVE" and new["code"].startswith("TS-CP-01-")

    sessions = client.get(url, headers=technician).json()
    by_id = {s["session"]["id"]: s["session"] for s in sessions}
    assert by_id[first["id"]]["status"] == "CLOSED"
    assert datetime.fromisoformat(by_id[first["id"]]["endedAt"]) == replaced_at
    assert [s["session"]["status"] for s in sessions].count("ACTIVE") == 1
    assert all(s["recordCount"] == 0 for s in sessions)

    closed = client.post(
        f"/api/v1/trap-sessions/{new['id']}/close", json={"note": "Kết thúc"}, headers=technician
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "CLOSED" and closed.json()["note"] == "Kết thúc"
    again = client.post(f"/api/v1/trap-sessions/{new['id']}/close", headers=technician)
    assert again.status_code == 409 and error_code(again) == "TRAP_SESSION_CLOSED"

    snapshot = client.get(f"/api/v1/stations/{station_id}", headers=technician).json()
    assert snapshot["currentSession"] is None
    overlapping = client.post(url, json={"startedAt": replaced_at.isoformat()}, headers=technician)
    assert overlapping.status_code == 422
    restarted = client.post(url, headers=technician)  # no body: starts now
    assert restarted.status_code == 201
    assert client.post("/api/v1/trap-sessions/987654/close", headers=technician).status_code == 404


# --------------------------------------------------------------------------- concurrency
async def test_concurrent_trap_session_starts_keep_one_active_session(
    database: Database, settings: Settings
) -> None:
    await seed_demo(database, settings, now=datetime.now(UTC) - timedelta(days=1))
    async with database.session() as session:
        station_id = await session.scalar(select(Station.id).where(Station.code == "CP-01"))
    assert station_id is not None

    async def start() -> object:
        async with database.session() as session:
            try:
                return await StationService(session).start_trap_session(
                    station_id, TrapSessionCreateRequest(), TECHNICIAN
                )
            except AppException as exc:
                return exc

    results = await asyncio.gather(*(start() for _ in range(4)))
    errors = [r for r in results if isinstance(r, AppException)]
    assert len(errors) < len(results)
    assert all(e.status_code in (409, 422) for e in errors)  # business errors, never 500

    async with database.session() as session:
        rows = list(
            await session.scalars(
                select(TrapSession)
                .where(TrapSession.station_id == station_id)
                .order_by(TrapSession.started_at)
            )
        )
    assert [r.status for r in rows].count(TrapSessionStatus.ACTIVE) == 1
    for earlier, later in zip(rows, rows[1:], strict=False):
        assert earlier.ended_at is not None and earlier.ended_at <= later.started_at


async def test_concurrent_duplicate_station_creation_rolls_back_cleanly(
    database: Database, settings: Settings
) -> None:
    await seed_demo(database, settings, now=datetime.now(UTC) - timedelta(days=1))
    async with database.session() as session:
        station = await session.scalar(select(Station).where(Station.code == "CP-01"))
    assert station is not None
    payload = StationCreateRequest.model_validate(
        station_payload(str(station.farm_id), str(station.plot_id), code="CP-77", deviceCode="")
    )

    async def create() -> object:
        async with database.session() as session:
            try:
                return await StationService(session).create(payload, TECHNICIAN)
            except AppException as exc:
                return exc

    results = await asyncio.gather(create(), create())
    conflicts = [r for r in results if isinstance(r, ConflictException)]
    assert len(conflicts) == 1 and conflicts[0].error_code == "STATION_CODE_EXISTS"

    async with database.session() as session:
        stations = await session.scalar(
            select(func.count()).select_from(Station).where(Station.code == "CP-77")
        )
        configs = await session.scalar(select(func.count()).select_from(StationConfig))
        sessions = await session.scalar(select(func.count()).select_from(TrapSession))
        activities = await session.scalar(
            select(func.count()).select_from(Activity).where(Activity.title.like("%CP-77%"))
        )
        statuses = set(await session.scalars(select(Station.device_status)))
        syncs = set(await session.scalars(select(Station.sync_status)))
    assert (stations, configs, sessions, activities) == (1, 3, 3, 1)
    assert DeviceStatus.ONLINE not in statuses and syncs == {SyncStatus.NEVER}
