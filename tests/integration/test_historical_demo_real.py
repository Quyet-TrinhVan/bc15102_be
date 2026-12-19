"""BE-10A.1 historical DEMO observations — REAL_POSTGRESQL + REAL_MINIO.

PostgreSQL and MinIO are the real agriguard-test services: every row and object
checked here is read back from them. The model is a fake detector returning a
chosen number of boxes (exact counts for monitoring/alert assertions), except in
``test_real_model_historical_observation`` (``real_model``: the approved checkpoint).
Fails (not skips) when the stack is unavailable. Test matrix: BE-10A.1 T01–T38.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from configs.settings import Settings
from scripts.import_sample_images import import_samples
from src.infrastructure.inference.yolo_engine import Detector, YoloInferenceEngine
from src.infrastructure.storage.minio_storage import MinioStorage
from src.modules.common import LOCAL_TZ
from tests.integration.detection_helpers import (
    analyze_bytes,
    confirm_payload,
    count,
    error_code,
    login,
    query,
    running_app,
    sample_files,
    seed,
    station_ids,
    synthetic_jpeg,
    truncate,
)
from tests.integration.test_business_api_real import boxes
from tests.integration.test_detection_faults_real import FakeDetector, FaultyStorage
from tests.support import real_settings

pytestmark = [pytest.mark.real_postgresql, pytest.mark.real_minio]

SESSIONS_SQL = (
    "SELECT id, station_id, code, status, origin, started_at, ended_at FROM trap_sessions"
    " ORDER BY id"
)
OVERLAP_SQL = (
    "SELECT count(*) AS n FROM trap_sessions a JOIN trap_sessions b"
    " ON a.station_id = b.station_id AND a.id < b.id"
    " AND tstzrange(a.started_at, a.ended_at) && tstzrange(b.started_at, b.ended_at)"
)


def local(day_offset: int, hour: int, minute: int = 0) -> datetime:
    """Local (Asia/Ho_Chi_Minh) wall-clock moment ``day_offset`` days from today."""
    day = datetime.now(LOCAL_TZ).date() + timedelta(days=day_offset)
    return datetime.combine(day, time(hour, minute), LOCAL_TZ)


def local_day(moment: datetime) -> date:
    return moment.astimezone(LOCAL_TZ).date()


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


@pytest.fixture(scope="module")
def checkpoint(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("fake-model-be10a1") / "v0" / "best.pt"
    path.parent.mkdir()
    path.write_bytes(b"dummy checkpoint for BE-10A.1 tests (never unpickled)")
    return path


def fake_settings(checkpoint: Path, *, historical: bool) -> Settings:
    return real_settings().model_copy(
        update={
            "AI_ENABLED": False,
            "AI_MODEL_PATH": str(checkpoint),
            "AI_MODEL_SHA256": hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
            "AI_MAX_PENDING_REQUESTS": 8,
            "DEMO_HISTORICAL_OBSERVATIONS_ENABLED": historical,
        }
    )


class Env:
    def __init__(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, dict[str, str]],
        stations: list[str],
        detector: FakeDetector,
        storage: FaultyStorage,
        settings: Settings,
    ) -> None:
        self.client = client
        self.h = headers
        self.stations = stations
        self.detector = detector
        self.storage = storage
        self.settings = settings

    async def analyze(
        self,
        data: bytes,
        moment: datetime | None,
        *,
        n: int = 3,
        station: str | None = None,
    ) -> httpx.Response:
        self.detector.outputs = boxes(n)
        return await analyze_bytes(
            self.client, self.h["FARMER"], station or self.stations[0], data, captured_at=moment
        )

    async def confirm(
        self, analyzed: dict[str, Any], verification: str = "VERIFIED", **kw: Any
    ) -> dict[str, Any]:
        response = await self.client.post(
            f"/api/v1/detections/{analyzed['detection']['id']}/confirm",
            headers=self.h["FARMER"],
            json=confirm_payload(analyzed, verification, **kw),
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def observe(
        self, data: bytes, moment: datetime | None, n: int, verification: str = "VERIFIED"
    ) -> dict[str, Any]:
        response = await self.analyze(data, moment, n=n)
        assert response.status_code == 201, response.text
        analyzed: dict[str, Any] = response.json()
        confirmed = await self.confirm(analyzed, verification)
        return {"analyzed": analyzed, "confirmed": confirmed}


async def _env(settings: Settings) -> AsyncIterator[Env]:
    await truncate(settings)
    await seed(settings)
    detector = FakeDetector()
    engine = YoloInferenceEngine(settings, detector_factory=lambda _p, _d: _as_detector(detector))
    await engine.initialize()
    inner = MinioStorage(settings)
    storage = FaultyStorage(inner)
    try:
        async with running_app(settings, engine=engine, storage=storage) as (_app, client):
            headers = {
                role: await login(client, role) for role in ("ADMIN", "FARMER", "TECHNICIAN")
            }
            stations = await station_ids(client, headers["FARMER"])
            yield Env(client, headers, stations, detector, storage, settings)
    finally:
        await engine.close()
        inner.close()
        await truncate(settings)


@pytest.fixture
async def env(checkpoint: Path) -> AsyncIterator[Env]:
    async for value in _env(fake_settings(checkpoint, historical=True)):
        yield value


@pytest.fixture
async def strict_env(checkpoint: Path) -> AsyncIterator[Env]:
    async for value in _env(fake_settings(checkpoint, historical=False)):
        yield value


def _as_detector(detector: FakeDetector) -> Detector:
    return detector


async def _field_sessions(settings: Settings) -> list[dict[str, Any]]:
    rows = await query(settings, SESSIONS_SQL)
    return [row for row in rows if row["origin"] == "FIELD"]


async def _assert_session_integrity(settings: Settings) -> None:
    overlaps = await query(settings, OVERLAP_SQL)
    assert overlaps[0]["n"] == 0  # T20
    active = await query(
        settings,
        "SELECT station_id, count(*) AS n FROM trap_sessions WHERE status = 'ACTIVE'"
        " GROUP BY station_id",
    )
    assert all(row["n"] == 1 for row in active) and len(active) == 2  # T21
    demo_active = await query(
        settings,
        "SELECT count(*) AS n FROM trap_sessions WHERE origin = 'DEMO_HISTORICAL'"
        " AND status <> 'CLOSED'",
    )
    assert demo_active[0]["n"] == 0


# ====================================================================== sessions
async def test_historical_session_created_reused_and_isolated(env: Env) -> None:
    settings = env.settings
    before = await _field_sessions(settings)
    photo = synthetic_jpeg(1)
    # T03/T05: before the ACTIVE session (seeded 20 days ago) and before installation.
    moment = local(-25, 17, 9)
    first = await env.analyze(photo, moment)
    assert first.status_code == 201, first.text
    body = first.json()
    image, trap = body["image"], body["trapSession"]
    assert image["capturedAtSource"] == "DEMO_OBSERVATION"
    assert parse(image["capturedAt"]) == moment  # T23: explicit moment kept as is
    assert trap["origin"] == "DEMO_HISTORICAL" and trap["status"] == "CLOSED"
    assert trap["code"].endswith("-DEMO") and trap["id"] == image["trapSessionId"]
    day = local_day(moment)
    assert parse(trap["startedAt"]) == datetime.combine(day, time(0), LOCAL_TZ)
    assert parse(trap["endedAt"]) == datetime.combine(day + timedelta(days=1), time(0), LOCAL_TZ)
    assert body["duplicate"] is False and body["detection"]["rawCount"] == 3

    # T09/T22: same photo, same day, another time → new observation, same DEMO session.
    later = await env.analyze(photo, moment + timedelta(hours=2))
    assert later.status_code == 201, later.text
    assert later.json()["trapSession"]["id"] == trap["id"]
    assert later.json()["detection"]["id"] != body["detection"]["id"]

    # T08: same photo, another day → another DEMO session (days are never merged).
    other_day = await env.analyze(photo, local(-26, 9, 0))
    assert other_day.status_code == 201, other_day.text
    assert other_day.json()["trapSession"]["id"] != trap["id"]

    # T10: same photo, same station, same moment → the PENDING draft, no new row.
    again = await env.analyze(photo, moment)
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert again.json()["detection"]["id"] == body["detection"]["id"]
    assert again.json()["trapSession"]["id"] == trap["id"]
    # Confirmed → the same submission is a 409, still no new row.
    await env.confirm(body)
    confirmed_again = await env.analyze(photo, moment)
    assert confirmed_again.status_code == 409
    assert error_code(confirmed_again) == "IMAGE_ALREADY_PROCESSED"

    # T11: same photo and moment on another station.
    other_station = await env.analyze(photo, moment, station=env.stations[1])
    assert other_station.status_code == 201, other_station.text
    assert other_station.json()["trapSession"]["stationId"] == env.stations[1]

    # T24: an explicit +07:00 offset is stored as the same UTC instant.
    offset_moment = local(-27, 6, 45)
    response = await env.client.post(
        "/api/v1/detections/analyze",
        headers=env.h["FARMER"],
        data={"stationId": env.stations[0], "capturedAt": offset_moment.isoformat()},
        files={"file": ("trap.jpg", synthetic_jpeg(2), "image/jpeg")},
    )
    assert response.status_code == 201, response.text
    assert "+07:00" in offset_moment.isoformat()
    stored = await query(
        settings,
        "SELECT captured_at FROM trap_images WHERE id = :i",
        i=int(response.json()["image"]["id"]),
    )
    assert stored[0]["captured_at"] == offset_moment.astimezone(UTC)

    assert await count(settings, "trap_images") == 5 and await count(settings, "detections") == 5
    sessions = await query(settings, SESSIONS_SQL)
    demo = [row for row in sessions if row["origin"] == "DEMO_HISTORICAL"]
    assert len(demo) == 4  # -25 (CP-01), -26 (CP-01), -25 (CP-02), -27 (CP-01)
    assert await _field_sessions(settings) == before  # T19: FIELD sessions untouched
    await _assert_session_integrity(settings)
    activity = await query(
        settings, "SELECT description FROM activities WHERE kind = 'DETECTION' ORDER BY id LIMIT 1"
    )
    assert "Quan sát lịch sử DEMO" in activity[0]["description"]
    assert trap["code"] in activity[0]["description"]


async def test_existing_session_is_used_and_empty_time_keeps_normal_identity(env: Env) -> None:
    settings = env.settings
    sessions = await query(settings, SESSIONS_SQL)
    active = next(row for row in sessions if row["station_id"] == int(env.stations[0]))
    # T02: a past moment inside the existing (ACTIVE) session: that session, unchanged.
    response = await env.analyze(synthetic_jpeg(3), local(-5, 8))
    assert response.status_code == 201, response.text
    assert response.json()["trapSession"]["id"] == str(active["id"])
    assert response.json()["trapSession"]["origin"] == "FIELD"
    assert await query(settings, SESSIONS_SQL) == sessions

    # T06/T13: no moment → server receive time and the normal identity: a double
    # submission returns the same draft instead of a second observation.
    photo = synthetic_jpeg(4)
    first, second = await asyncio.gather(env.analyze(photo, None), env.analyze(photo, None))
    statuses = sorted([first.status_code, second.status_code])
    assert statuses == [200, 201], (first.text, second.text)
    assert first.json()["detection"]["id"] == second.json()["detection"]["id"]
    assert first.json()["image"]["capturedAtSource"] == "UPLOAD_TIME"
    assert await count(settings, "trap_images") == 2
    assert await query(settings, SESSIONS_SQL) == sessions


async def test_sample_image_at_an_explicit_moment_today_uses_the_active_session(
    env: Env,
) -> None:
    # T01: a real sample photo (imported into the test bucket) at an explicit moment of today
    # lies inside the seeded ACTIVE session: no DEMO session, the moment is kept as chosen.
    settings = env.settings
    storage = MinioStorage(settings)
    try:
        await import_samples(storage, settings)
    finally:
        storage.close()
    sessions = await query(settings, SESSIONS_SQL)
    active = next(row for row in sessions if row["station_id"] == int(env.stations[0]))
    sample = (await env.client.get("/api/v1/detections/samples", headers=env.h["FARMER"])).json()[0]
    moment = datetime.now(LOCAL_TZ).replace(second=0, microsecond=0) - timedelta(minutes=2)
    env.detector.outputs = boxes(2)
    response = await env.client.post(
        "/api/v1/detections/analyze",
        headers=env.h["FARMER"],
        data={
            "stationId": env.stations[0],
            "sampleId": sample["key"],
            "source": "SAMPLE",
            "capturedAt": moment.isoformat(),
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["image"]["source"] == "SAMPLE"
    assert body["image"]["capturedAtSource"] == "DEMO_OBSERVATION"
    assert parse(body["image"]["capturedAt"]) == moment
    assert body["trapSession"]["id"] == str(active["id"])
    assert body["trapSession"]["origin"] == "FIELD"
    assert len(body["detection"]["boxes"]) == 2
    assert await query(settings, SESSIONS_SQL) == sessions


async def test_future_and_invalid_requests_leave_nothing(env: Env) -> None:
    settings = env.settings
    sessions = await query(settings, SESSIONS_SQL)
    # T07: future moment.
    future = await env.analyze(synthetic_jpeg(5), datetime.now(UTC) + timedelta(hours=2))
    assert future.status_code == 422 and error_code(future) == "INVALID_CAPTURE_TIME"
    # T16: invalid image with a historical moment of a day without session.
    invalid = await env.analyze(b"not an image at all", local(-30, 10))
    assert invalid.status_code in (415, 422), invalid.text
    # T17: failed inference.
    env.detector.error = RuntimeError("simulated inference failure")
    try:
        failed = await env.analyze(synthetic_jpeg(6), local(-31, 10))
    finally:
        env.detector.error = None
    assert failed.status_code >= 500
    # T18: storage failure on the original upload.
    env.storage.fail_put = settings.MINIO_BUCKET_ORIGINALS
    try:
        unavailable = await env.analyze(synthetic_jpeg(7), local(-32, 10))
    finally:
        env.storage.fail_put = None
    assert unavailable.status_code == 503, unavailable.text
    assert await query(settings, SESSIONS_SQL) == sessions  # no empty DEMO session
    for table in ("trap_images", "detections", "detection_boxes", "activities"):
        assert await count(settings, table) == 0, table
    # Objects written by the failed inference were compensated (removed).
    for bucket, key in env.storage.deleted:
        assert not await env.storage.inner.object_exists(bucket, key)


async def test_concurrent_identical_historical_submissions(env: Env) -> None:
    # T12: two identical requests for a day without session: one session, one image.
    photo = synthetic_jpeg(8)
    moment = local(-40, 7, 30)
    first, second = await asyncio.gather(env.analyze(photo, moment), env.analyze(photo, moment))
    assert sorted([first.status_code, second.status_code]) == [200, 201], (
        first.text,
        second.text,
    )
    assert first.json()["detection"]["id"] == second.json()["detection"]["id"]
    assert await count(env.settings, "trap_images") == 1
    demo = await query(
        env.settings, "SELECT count(*) AS n FROM trap_sessions WHERE origin = 'DEMO_HISTORICAL'"
    )
    assert demo[0]["n"] == 1
    # The losing request's objects were removed again (no orphan objects).
    for bucket, key in env.storage.deleted:
        assert not await env.storage.inner.object_exists(bucket, key)
    await _assert_session_integrity(env.settings)


async def test_disabled_mode_keeps_strict_resolution(strict_env: Env) -> None:
    # T14: the same request with the mode off is refused; nothing is written.
    env = strict_env
    response = await env.analyze(synthetic_jpeg(9), local(-25, 17, 9))
    assert response.status_code == 422 and error_code(response) == "TRAP_SESSION_NOT_FOUND"
    assert "Chế độ quan sát lịch sử DEMO đang tắt" in response.json()["detail"]
    assert await count(env.settings, "trap_images") == 0
    sessions = await query(env.settings, SESSIONS_SQL)
    assert all(row["origin"] == "FIELD" for row in sessions) and len(sessions) == 2
    # Normal mode: an explicit moment inside the session is a CLIENT capture time and the
    # same photo again in that session is the existing draft (strict identity, OD-12).
    photo = synthetic_jpeg(10)
    first = await env.analyze(photo, local(-5, 8))
    assert first.status_code == 201 and first.json()["image"]["capturedAtSource"] == "CLIENT"
    other_time = await env.analyze(photo, local(-4, 8))
    assert other_time.status_code == 200 and other_time.json()["duplicate"] is True
    settings_body = (await env.client.get("/api/v1/settings", headers=env.h["FARMER"])).json()
    assert settings_body["demoHistoricalObservations"] is False


# ====================================================================== monitoring
async def test_monitoring_reports_and_alerts_use_the_observation_moment(env: Env) -> None:
    settings = env.settings
    station = env.stations[0]
    body = (await env.client.get("/api/v1/settings", headers=env.h["FARMER"])).json()
    assert body["demoHistoricalObservations"] is True
    photo = synthetic_jpeg(11)
    d2, d1, d3 = local(-24, 16), local(-25, 9), local(-23, 10)
    # T31: inserted out of order (the later day first).
    later = await env.observe(photo, d2, 9, "VERIFIED")  # T27
    earlier = await env.analyze(photo, d1, n=6)
    assert earlier.status_code == 201
    adjusted = await env.confirm(  # T28: one model box rejected → 5
        earlier.json(),
        "ADJUSTED",
        adjust=lambda bs: [dict(b, rejected=(i == 0)) for i, b in enumerate(bs)],
    )
    assert adjusted["detection"]["verification"] == "ADJUSTED"
    assert adjusted["detection"]["verifiedCount"] == 5
    rejected = await env.observe(photo, d3, 12, "REJECTED")  # T29
    assert rejected["confirmed"]["record"] is None

    # T35: historical observations (closed DEMO sessions) never raise a current alert,
    # even above the WARNING/CRITICAL thresholds.
    for result in (later["confirmed"], adjusted):
        assert result["alert"] is None
    assert await count(settings, "alerts") == 0 and await count(settings, "notifications") == 0

    # T30: records and trend at the chosen days; REJECTED is not an observed zero.
    params = {"stationId": station, "from": str(local_day(d1)), "to": str(local_day(d3))}
    records = (
        await env.client.get("/api/v1/monitoring/records", headers=env.h["FARMER"], params=params)
    ).json()
    assert [parse(r["capturedAt"]) for r in records] == [d2, d1]
    assert [r["trapCount"] for r in records] == [9, 5]
    assert all(r["capturedAtSource"] == "DEMO_OBSERVATION" for r in records)
    assert all(r["sessionCode"].endswith("-DEMO") for r in records)
    assert [r["newCount"] for r in records] == [9, 5]  # one DEMO session per day: baselines
    trend = (
        await env.client.get(
            "/api/v1/monitoring/trend",
            headers=env.h["FARMER"],
            params={"from": str(local_day(d1)), "to": str(local_day(d3)), "stationIds": station},
        )
    ).json()
    values = [point[station] for point in trend["points"]]
    assert values == [5, 9, None]  # d1, d2, d3 (REJECTED only: no data, not 0)

    # T32/T31: the current snapshot keeps the ACTIVE session without current data; the
    # latest record is chosen by observation moment, not by insertion order.
    snapshot = (await env.client.get(f"/api/v1/stations/{station}", headers=env.h["FARMER"])).json()
    assert snapshot["currentSession"]["origin"] == "FIELD"
    assert snapshot["currentSession"]["status"] == "ACTIVE"
    assert snapshot["hasCurrentData"] is False and snapshot["latestCount"] == 0
    assert parse(snapshot["latestRecord"]["capturedAt"]) == d2
    summary = (await env.client.get("/api/v1/monitoring/summary", headers=env.h["FARMER"])).json()
    assert summary["openAlerts"] == 0

    # T33/T34: report preview and CSV for the historical range.
    report_params = {"type": "PEST_MONITORING", "stationId": station, **params}
    preview = await env.client.post(
        "/api/v1/reports/preview", headers=env.h["FARMER"], json=report_params
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert any("2 quan sát lịch sử DEMO" in text for text in data["disclaimer"])
    assert len(data["table"]["rows"]) == 2
    generated = await env.client.post(
        "/api/v1/reports", headers=env.h["FARMER"], json=report_params
    )
    assert generated.status_code == 201, generated.text
    report_id = generated.json()["report"]["id"]
    download = await env.client.get(
        f"/api/v1/reports/{report_id}/download", headers=env.h["FARMER"]
    )
    assert download.status_code == 200, download.text
    text = download.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    flat = "\n".join(",".join(row) for row in rows)
    assert "quan sát lịch sử DEMO" in flat and "-DEMO" in flat

    # T36: a normal current observation still drives the alert engine.
    current = await env.observe(synthetic_jpeg(12), None, 6)
    alert = current["confirmed"]["alert"]
    assert alert is not None and alert["level"] == "WARNING"
    assert await count(settings, "alerts") == 1
    await _assert_session_integrity(settings)


# ====================================================================== real model
@pytest.mark.real_model
async def test_real_model_historical_observation(checkpoint: Path) -> None:
    """T26: the approved checkpoint on a dataset photo, reused on two past days."""
    settings = real_settings().model_copy(
        update={"AI_ENABLED": True, "DEMO_HISTORICAL_OBSERVATIONS_ENABLED": True}
    )
    await truncate(settings)
    await seed(settings)
    try:
        async with running_app(settings) as (_app, client):
            headers = await login(client, "FARMER")
            station = (await station_ids(client, headers))[0]
            data = sample_files()[0].read_bytes()
            results = []
            for moment in (local(-25, 17, 9), local(-24, 8, 0)):
                response = await analyze_bytes(
                    client, headers, station, data, captured_at=moment, file_name="real.jpg"
                )
                assert response.status_code == 201, response.text
                results.append(response.json())
            first, second = results
            for body in results:
                detection = body["detection"]
                assert detection["mode"] == "MODEL"
                assert detection["rawCount"] == len(detection["boxes"])
                assert body["trapSession"]["origin"] == "DEMO_HISTORICAL"
            # Same photo, same model: the same count (no random or hardcoded count).
            assert first["detection"]["rawCount"] == second["detection"]["rawCount"]
            assert first["trapSession"]["id"] != second["trapSession"]["id"]
            confirmed = await client.post(
                f"/api/v1/detections/{first['detection']['id']}/confirm",
                headers=headers,
                json=confirm_payload(first, "VERIFIED"),
            )
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["record"]["trapCount"] == first["detection"]["rawCount"]
            assert confirmed.json()["alert"] is None  # closed DEMO session: no current alert
            rows = await query(
                settings,
                "SELECT d.model_sha256, d.processed_at, i.captured_at, i.uploaded_at"
                " FROM detections d JOIN trap_images i ON i.id = d.trap_image_id ORDER BY d.id",
            )
            assert all(row["model_sha256"] == settings.AI_MODEL_SHA256 for row in rows)
            # Observation moment (chosen) ≠ receive/analysis time (server clock).
            assert all(row["captured_at"] < row["uploaded_at"] - timedelta(days=20) for row in rows)
    finally:
        await truncate(settings)
