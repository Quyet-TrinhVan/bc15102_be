"""REAL_POSTGRESQL + REAL_MINIO + REAL_MODEL: BE-07 detection workflow.

The app runs in-process (ASGI client, lifespan included) with ``AI_ENABLED=true``
against the PostgreSQL and MinIO of the agriguard-test stack and the real YOLO
checkpoint (CPU). Images are the owner-provided files in ``datasets/test/images``.
Model counts are never asserted against fixed numbers: expectations are derived
from what the model returned (no accuracy evaluation, no benchmark).
Fails (not skips) when the stack is unavailable.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config

from configs.settings import PROJECT_ROOT, Settings
from scripts.import_sample_images import import_samples
from src.infrastructure.storage.minio_storage import MinioStorage
from src.modules.common import LOCAL_TZ
from tests.integration.detection_helpers import (
    analyze_bytes,
    confirm_payload,
    count,
    error_code,
    login,
    path_of,
    query,
    running_app,
    sample_files,
    seed,
    sha256,
    station_ids,
    truncate,
)
from tests.support import real_settings

pytestmark = [pytest.mark.real_postgresql, pytest.mark.real_minio, pytest.mark.real_model]


@pytest.fixture(scope="module")
def settings() -> Settings:
    base = real_settings()
    assert base.DEMO_AUTH_ENABLED and base.IMAGE_URL_SECRET is not None
    return base.model_copy(update={"AI_ENABLED": True})


@pytest.fixture(scope="module", autouse=True)
def _prepared(settings: Settings) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["settings"] = settings
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")

    async def _import() -> None:
        storage = MinioStorage(settings)
        try:
            await storage.verify_buckets()
            await import_samples(storage, settings)
            again = await import_samples(storage, settings)
            # Idempotent: a second run uploads nothing and keeps the manifest.
            assert (again.uploaded, again.already_present, again.invalid) == (0, 10, [])
            assert again.manifest_updated is False and again.catalog_size == 10
        finally:
            storage.close()

    asyncio.run(_import())


@pytest.fixture
async def env(settings: Settings) -> AsyncIterator[dict[str, Any]]:
    await truncate(settings)
    started = await seed(settings)
    storage = MinioStorage(settings)
    async with running_app(settings) as (_app, client):
        headers = await login(client, "FARMER")
        stations = await station_ids(client, headers)
        yield {
            "client": client,
            "headers": headers,
            "stations": stations,
            "started": started,
            "storage": storage,
        }
    storage.close()
    await truncate(settings)


def _local(day_offset: int, hour: int, minute: int = 0) -> datetime:
    """A local (Asia/Ho_Chi_Minh) wall-clock moment ``day_offset`` days from today."""
    day = datetime.now(LOCAL_TZ).date() + timedelta(days=day_offset)
    return datetime.combine(day, time(hour, minute), LOCAL_TZ)


# --------------------------------------------------------------------------- upload + verify
async def test_upload_verify_persists_rows_objects_and_record(
    env: dict[str, Any], settings: Settings
) -> None:
    client: httpx.AsyncClient = env["client"]
    headers = env["headers"]
    station = env["stations"][0]
    data = sample_files()[1].read_bytes()
    captured = _local(-5, 8)

    response = await analyze_bytes(
        client, headers, station, data, captured_at=captured, file_name="../../evil name.jpg"
    )
    assert response.status_code == 201, response.text
    body = response.json()
    image, detection = body["image"], body["detection"]
    assert body["duplicate"] is False
    assert detection["verification"] == "PENDING" and detection["verifiedCount"] is None
    assert detection["mode"] == "MODEL"
    assert detection["rawCount"] == detection["count"] == len(detection["boxes"])
    assert detection["modelSha256"] == settings.AI_MODEL_SHA256
    assert (detection["confidenceThreshold"], detection["iouThreshold"]) == (0.25, 0.7)
    assert (detection["imageSize"], detection["inferenceDevice"]) == (640, "cpu")
    assert all(box["source"] == "MODEL" and box["label"] for box in detection["boxes"])
    assert image["source"] == "UPLOAD" and image["capturedAtSource"] == "CLIENT"
    assert image["syncedAt"] is None and image["uploadedBy"] == "usr_farmer"
    assert "/" not in image["fileName"] and ".." not in image["fileName"]
    assert datetime.fromisoformat(image["capturedAt"]) == captured

    rows = await query(
        settings,
        "SELECT i.sha256, i.bucket, i.object_key, i.size_bytes, d.verification_status,"
        " d.model_pest_count, d.verified_count, d.annotated_object_key"
        " FROM trap_images i JOIN detections d ON d.trap_image_id = i.id",
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["sha256"] == sha256(data) and row["size_bytes"] == len(data)
    assert row["bucket"] == settings.MINIO_BUCKET_ORIGINALS
    assert row["object_key"].startswith("trap-images/") and "evil" not in row["object_key"]
    assert row["verification_status"] == "PENDING" and row["verified_count"] is None
    assert await count(settings, "detection_boxes") == detection["rawCount"]
    storage: MinioStorage = env["storage"]
    assert await storage.get_bytes(row["bucket"], row["object_key"]) == data
    assert row["annotated_object_key"] and row["annotated_object_key"].startswith("annotated/")
    assert await storage.object_exists(
        settings.MINIO_BUCKET_DETECTIONS, row["annotated_object_key"]
    )

    # Signed proxy: original bytes unchanged; annotated rendered JPEG; no login needed.
    original = await client.get(path_of(image["imageRef"]))
    assert original.status_code == 200 and original.content == data
    assert original.headers["content-type"] == "image/jpeg"
    assert original.headers["cache-control"].startswith("private, max-age=")
    assert original.headers["x-content-type-options"] == "nosniff"
    annotated = await client.get(path_of(detection["annotatedImageRef"]))
    assert annotated.status_code == 200 and annotated.headers["content-type"] == "image/jpeg"
    assert annotated.content != data

    # No device synchronisation is claimed for a manual upload.
    station_row = await query(
        settings, "SELECT last_sync_at, sync_status FROM stations WHERE id = :id", id=int(station)
    )
    assert station_row[0]["last_sync_at"] is None and station_row[0]["sync_status"] == "NEVER"

    listed = await client.get("/api/v1/detections", headers=headers)
    assert listed.json() == []  # drafts are hidden by default
    drafts = await client.get("/api/v1/detections?verification=PENDING", headers=headers)
    assert [item["detection"]["id"] for item in drafts.json()] == [detection["id"]]

    wrong = confirm_payload(body, "VERIFIED")
    wrong["detectionId"] = "999999"
    mismatch = await client.post(
        f"/api/v1/detections/{detection['id']}/confirm", headers=headers, json=wrong
    )
    assert mismatch.status_code == 422 and error_code(mismatch) == "DETECTION_MISMATCH"

    activities_before = await count(settings, "activities")
    payload = confirm_payload(body, "VERIFIED")
    confirmed = await client.post(
        f"/api/v1/detections/{detection['id']}/confirm", headers=headers, json=payload
    )
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()
    assert result["unchanged"] is False
    # BE-08 (intentional change, was always null): the alert engine raises an alert in the
    # same transaction when the verified count reaches a configured level >= the minimum
    # alert level (seed: WATCH). Expected values come from the model output + thresholds.
    raises_alert = result["record"]["riskLevel"] != "NORMAL"
    if raises_alert:
        assert result["alert"]["level"] == result["record"]["riskLevel"]
        assert result["alert"]["pestCount"] == detection["rawCount"]
        assert result["alert"]["detectionId"] == detection["id"]
        assert result["alert"]["status"] == "NEW"
    else:
        assert result["alert"] is None
    assert result["detection"]["verification"] == "VERIFIED"
    assert result["detection"]["verifiedCount"] == detection["rawCount"]
    assert result["detection"]["verifiedBy"] == "usr_farmer"
    record = result["record"]
    assert record["trapCount"] == detection["rawCount"]
    assert record["newCount"] == detection["rawCount"]  # first observation = baseline
    assert record["syncedAt"] is None
    expected_activities = activities_before + 1 + (1 if raises_alert else 0)
    assert await count(settings, "activities") == expected_activities
    assert await count(settings, "alerts") == (1 if raises_alert else 0)
    db_row = await query(settings, "SELECT verified_count, verified_by FROM detections")
    assert db_row[0] == {"verified_count": detection["rawCount"], "verified_by": "usr_farmer"}

    # Identical retry: 200 unchanged, no new activity; a different decision: 409.
    retry = await client.post(
        f"/api/v1/detections/{detection['id']}/confirm", headers=headers, json=payload
    )
    assert retry.status_code == 200 and retry.json()["unchanged"] is True
    assert await count(settings, "activities") == expected_activities
    assert await count(settings, "alerts") == (1 if raises_alert else 0)
    assert (retry.json()["alert"] or {}).get("id") == (result["alert"] or {}).get("id")
    other = await client.post(
        f"/api/v1/detections/{detection['id']}/confirm",
        headers=headers,
        json=confirm_payload(body, "REJECTED"),
    )
    assert other.status_code == 409 and error_code(other) == "DETECTION_ALREADY_CONFIRMED"
    discard = await client.delete(f"/api/v1/detections/{detection['id']}", headers=headers)
    assert discard.status_code == 409 and error_code(discard) == "DETECTION_NOT_PENDING"

    detail = await client.get(f"/api/v1/detections/{detection['id']}", headers=headers)
    assert (
        detail.status_code == 200
        and detail.json()["detection"]["verifiedCount"] == detection["rawCount"]
    )
    images = await client.get(f"/api/v1/stations/{station}/images", headers=headers)
    assert [item["id"] for item in images.json()] == [image["id"]]
    assert images.json()[0]["verification"] == "VERIFIED"
    summary = (await client.get("/api/v1/monitoring/summary", headers=headers)).json()
    assert summary["latestTotalCount"] == detection["rawCount"]
    assert summary["stationsWithData"] == 1


# ------------------------------------------------- samples, adjust, reject, discard
async def test_sample_adjust_reject_and_discard(env: dict[str, Any], settings: Settings) -> None:
    client: httpx.AsyncClient = env["client"]
    headers = env["headers"]
    station = env["stations"][0]
    storage: MinioStorage = env["storage"]

    samples = (await client.get("/api/v1/detections/samples", headers=headers)).json()
    assert len(samples) == 10
    assert all(s["stationId"] is None and s["expectedCount"] is None for s in samples)
    sample = samples[2]
    fetched = await client.get(path_of(sample["imageRef"]))
    assert fetched.status_code == 200
    sample_sha = sha256(fetched.content)

    analyzed = await client.post(
        "/api/v1/detections/analyze",
        headers=headers,
        data={"stationId": station, "sampleId": sample["key"], "source": "SAMPLE"},
    )
    assert analyzed.status_code == 201, analyzed.text
    body = analyzed.json()
    assert body["image"]["source"] == "SAMPLE"
    row = (await query(settings, "SELECT object_key, sha256 FROM trap_images"))[0]
    assert row["object_key"].startswith("trap-images/") and row["sha256"] == sample_sha

    unknown = await client.post(
        "/api/v1/detections/analyze",
        headers=headers,
        data={"stationId": station, "sampleId": "smp-ffffffffffffffff"},
    )
    assert unknown.status_code == 404 and error_code(unknown) == "SAMPLE_NOT_FOUND"

    detection = body["detection"]
    manual = {"x": 0.1, "y": 0.1, "w": 0.02, "h": 0.02, "source": "MANUAL", "confidence": None}

    def adjust(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if boxes:
            boxes[0]["rejected"] = True
        return [*boxes, manual]

    expected = detection["rawCount"] - (1 if detection["boxes"] else 0) + 1
    url = f"/api/v1/detections/{detection['id']}/confirm"
    claimed = await client.post(
        url, headers=headers, json=confirm_payload(body, "VERIFIED", adjust=adjust)
    )
    assert claimed.status_code == 422 and error_code(claimed) == "VERIFICATION_MISMATCH"
    for bad in (
        {**manual, "x": 0.99, "w": 0.05},
        {**manual, "confidence": 1},
        {**manual, "label": "other_class"},
    ):
        invalid_payload = confirm_payload(body, "ADJUSTED")
        invalid_payload["boxes"].append(bad)
        invalid = await client.post(url, headers=headers, json=invalid_payload)
        assert invalid.status_code == 422, bad
        assert error_code(invalid) == "INVALID_BOUNDING_BOX", bad
    adjusted = await client.post(
        url, headers=headers, json=confirm_payload(body, "ADJUSTED", adjust=adjust)
    )
    assert adjusted.status_code == 200, adjusted.text
    result = adjusted.json()
    assert result["detection"]["verification"] == "ADJUSTED"
    assert result["detection"]["rawCount"] == detection["rawCount"]  # model output immutable
    assert result["record"]["trapCount"] == expected == result["detection"]["verifiedCount"]
    manual_rows = await query(
        settings, "SELECT confidence FROM detection_boxes WHERE source = 'MANUAL'"
    )
    assert manual_rows == [{"confidence": None}]

    # REJECTED: no observation, verified_count stays NULL, still listed as a result.
    files = sample_files()
    rejected_body = (
        await analyze_bytes(
            client, headers, station, files[3].read_bytes(), captured_at=_local(-4, 9)
        )
    ).json()
    rejected = await client.post(
        f"/api/v1/detections/{rejected_body['detection']['id']}/confirm",
        headers=headers,
        json=confirm_payload(rejected_body, "REJECTED"),
    )
    assert rejected.status_code == 200 and rejected.json()["record"] is None
    status_row = await query(
        settings,
        "SELECT verification_status, verified_count FROM detections WHERE id = :id",
        id=int(rejected_body["detection"]["id"]),
    )
    assert status_row == [{"verification_status": "REJECTED", "verified_count": None}]
    records = (await client.get("/api/v1/monitoring/records", headers=headers)).json()
    assert [r["detectionId"] for r in records] == [detection["id"]]
    listed = (await client.get("/api/v1/detections", headers=headers)).json()
    assert {item["detection"]["id"] for item in listed} == {
        detection["id"],
        rejected_body["detection"]["id"],
    }

    # Discard a draft: rows and its own objects go, the sample object stays.
    draft = await client.post(
        "/api/v1/detections/analyze",
        headers=headers,
        data={"stationId": env["stations"][1], "sampleId": sample["key"]},
    )
    assert draft.status_code == 201
    draft_id = draft.json()["detection"]["id"]
    keys = (
        await query(
            settings,
            "SELECT i.object_key, d.annotated_object_key FROM detections d"
            " JOIN trap_images i ON i.id = d.trap_image_id WHERE d.id = :id",
            id=int(draft_id),
        )
    )[0]
    before = await count(settings, "activities")
    gone = await client.delete(f"/api/v1/detections/{draft_id}", headers=headers)
    assert gone.status_code == 204 and gone.content == b""
    assert await count(settings, "activities") == before + 1
    assert not await query(settings, "SELECT id FROM detections WHERE id = :id", id=int(draft_id))
    assert not await storage.object_exists(settings.MINIO_BUCKET_ORIGINALS, keys["object_key"])
    assert not await storage.object_exists(
        settings.MINIO_BUCKET_DETECTIONS, keys["annotated_object_key"]
    )
    assert await storage.object_exists(settings.MINIO_BUCKET_ORIGINALS, f"samples/{sample_sha}.jpg")
    again = await client.delete(f"/api/v1/detections/{draft_id}", headers=headers)
    assert again.status_code == 404 and error_code(again) == "DETECTION_NOT_FOUND"


# ------------------------------------------------- duplicates, sessions, capture time
async def test_duplicates_sessions_and_capture_time(
    env: dict[str, Any], settings: Settings
) -> None:
    client: httpx.AsyncClient = env["client"]
    headers = env["headers"]
    station = env["stations"][0]
    files = sample_files()
    data = files[4].read_bytes()

    first = await analyze_bytes(client, headers, station, data, captured_at=_local(-6, 7))
    assert first.status_code == 201
    pending_dup = await analyze_bytes(client, headers, station, data, captured_at=_local(-3, 7))
    assert pending_dup.status_code == 200 and pending_dup.json()["duplicate"] is True
    assert pending_dup.json()["detection"]["id"] == first.json()["detection"]["id"]
    confirmed = await client.post(
        f"/api/v1/detections/{first.json()['detection']['id']}/confirm",
        headers=headers,
        json=confirm_payload(first.json(), "VERIFIED"),
    )
    assert confirmed.status_code == 200
    processed = await analyze_bytes(client, headers, station, data)
    assert processed.status_code == 409 and error_code(processed) == "IMAGE_ALREADY_PROCESSED"
    assert await count(settings, "trap_images") == 1

    # A new trap sheet closes the old one; the same bytes are a new image there.
    old_session = first.json()["image"]["trapSessionId"]
    new_start = datetime.now(UTC).replace(microsecond=0) - timedelta(days=1)
    created = await client.post(
        f"/api/v1/stations/{station}/trap-sessions",
        headers=await login(client, "TECHNICIAN"),
        json={"startedAt": new_start.isoformat()},
    )
    assert created.status_code == 201, created.text
    new_session = created.json()["id"]
    again = await analyze_bytes(client, headers, station, data)
    assert again.status_code == 201
    assert again.json()["image"]["trapSessionId"] == new_session != old_session
    assert again.json()["image"]["capturedAtSource"] == "UPLOAD_TIME"

    # A capture inside the closed session's range belongs to that session.
    late = await analyze_bytes(
        client, headers, station, files[5].read_bytes(), captured_at=new_start - timedelta(hours=2)
    )
    assert late.status_code == 201 and late.json()["image"]["trapSessionId"] == old_session

    before_any = env["started"] - timedelta(hours=1)
    outside = await analyze_bytes(
        client, headers, station, files[6].read_bytes(), captured_at=before_any
    )
    assert outside.status_code == 422 and error_code(outside) == "TRAP_SESSION_NOT_FOUND"
    future = await analyze_bytes(
        client,
        headers,
        station,
        files[6].read_bytes(),
        captured_at=datetime.now(UTC) + timedelta(hours=1),
    )
    assert future.status_code == 422 and error_code(future) == "INVALID_CAPTURE_TIME"
    missing = await analyze_bytes(client, headers, "999999", files[6].read_bytes())
    assert missing.status_code == 404 and error_code(missing) == "STATION_NOT_FOUND"
    assert await count(settings, "trap_images") == 3  # refused requests stored nothing


# --------------------------------------------------------------------------- monitoring semantics
async def test_monitoring_semantics_from_persisted_observations(
    env: dict[str, Any], settings: Settings
) -> None:
    client: httpx.AsyncClient = env["client"]
    headers = env["headers"]
    station_a, station_b = env["stations"]
    files = sample_files()

    async def observe(
        index: int, captured: datetime, verification: str, adjust: Any = None
    ) -> dict[str, Any]:
        analyzed = await analyze_bytes(
            client, headers, station_a, files[index].read_bytes(), captured_at=captured
        )
        assert analyzed.status_code == 201, analyzed.text
        saved = await client.post(
            f"/api/v1/detections/{analyzed.json()['detection']['id']}/confirm",
            headers=headers,
            json=confirm_payload(analyzed.json(), verification, adjust=adjust),
        )
        assert saved.status_code == 200, saved.text
        record: dict[str, Any] = saved.json()["record"]
        return record

    def add_three(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        extra = [
            {"x": 0.05 * i, "y": 0.9, "w": 0.01, "h": 0.01, "source": "MANUAL", "confidence": None}
            for i in (1, 2, 3)
        ]
        return [*boxes, *extra]

    def reject_all(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**box, "rejected": True} for box in boxes] + [
            {
                "x": 0.5,
                "y": 0.5,
                "w": 0.01,
                "h": 0.01,
                "source": "MANUAL",
                "confidence": None,
                "rejected": True,
            }
        ]

    # 00:30 local on day -9 is 17:30 UTC on the previous day: grouped by the local date.
    t1, t2, t3 = _local(-9, 0, 30), _local(-8, 8), _local(-7, 8)
    r1 = await observe(0, t1, "VERIFIED")
    r2 = await observe(7, t2, "ADJUSTED", add_three)
    r3 = await observe(8, t3, "ADJUSTED", reject_all)
    c1, c2, c3 = r1["trapCount"], r2["trapCount"], r3["trapCount"]
    assert c3 == 0  # every box rejected: a verified zero, not missing data
    assert r1["newCount"] == c1
    records = {
        r["detectionId"]: r
        for r in (await client.get("/api/v1/monitoring/records", headers=headers)).json()
    }
    assert records[r2["detectionId"]]["newCount"] == (c2 - c1 if c2 >= c1 else None)
    assert records[r3["detectionId"]]["newCount"] == (0 if c2 == 0 else None)  # decrease -> null

    # A PENDING draft is counted apart and never becomes an observation.
    pending = await analyze_bytes(
        client, headers, station_a, files[9].read_bytes(), captured_at=_local(-6, 8)
    )
    assert pending.status_code == 201
    stats = (await client.get("/api/v1/monitoring/stats", headers=headers)).json()
    assert (stats["totalRecords"], stats["pendingRecords"]) == (3, 1)
    assert stats["currentTrapTotal"] == c3
    assert len((await client.get("/api/v1/monitoring/records", headers=headers)).json()) == 3

    # Local-date grouping (Asia/Ho_Chi_Minh).
    day1 = t1.date().isoformat()
    utc_day = t1.astimezone(UTC).date().isoformat()
    assert day1 != utc_day
    on_day = await client.get(f"/api/v1/monitoring/records?from={day1}&to={day1}", headers=headers)
    assert [r["detectionId"] for r in on_day.json()] == [r1["detectionId"]]
    on_utc_day = await client.get(
        f"/api/v1/monitoring/records?from={utc_day}&to={utc_day}", headers=headers
    )
    assert on_utc_day.json() == []
    trend = (
        await client.get(f"/api/v1/monitoring/trend?from={utc_day}&to={day1}", headers=headers)
    ).json()
    by_key = {point["key"]: point for point in trend["points"]}
    assert by_key[day1][station_a] == c1 and by_key[utc_day][station_a] is None
    assert by_key[day1][station_b] is None  # no observation: null, never zero-filled

    # Zero vs missing: station A has a verified zero, station B has no data.
    summary = (await client.get("/api/v1/monitoring/summary", headers=headers)).json()
    assert (summary["latestTotalCount"], summary["stationsWithData"]) == (0, 1)
    plots = {
        p["plotCode"]: p
        for p in (await client.get("/api/v1/monitoring/plots", headers=headers)).json()
    }
    assert plots["PLOT-A"]["hasCurrentData"] is True and plots["PLOT-A"]["currentCount"] == 0
    assert plots["PLOT-B"]["hasCurrentData"] is False and plots["PLOT-B"]["observationCount"] == 0

    # A new trap sheet: its first observation is a fresh baseline, current = new session.
    started = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=3)
    created = await client.post(
        f"/api/v1/stations/{station_a}/trap-sessions",
        headers=await login(client, "TECHNICIAN"),
        json={"startedAt": started.isoformat()},
    )
    assert created.status_code == 201
    summary = (await client.get("/api/v1/monitoring/summary", headers=headers)).json()
    assert summary["stationsWithData"] == 0  # the active session has no observation yet
    r4 = await observe(1, started + timedelta(hours=1), "VERIFIED")
    assert r4["newCount"] == r4["trapCount"]
    assert r4["trapSessionId"] == created.json()["id"]
    summary = (await client.get("/api/v1/monitoring/summary", headers=headers)).json()
    assert summary["latestTotalCount"] == r4["trapCount"]

    activities = (await client.get("/api/v1/activities", headers=headers)).json()
    assert activities and all("token" not in a["description"].lower() for a in activities)


# --------------------------------------------------------------- BE-10A FIX-01: box source
async def test_box_source_contract_on_real_inference(
    env: dict[str, Any], settings: Settings
) -> None:
    """A malformed confirmation (missing/null/invalid ``source``, forged, duplicated or
    edited model boxes, a manual box reusing a model id) is a 422 that changes nothing;
    a valid one counts each model box once. Counts come from the model output."""
    client: httpx.AsyncClient = env["client"]
    headers = env["headers"]
    station = env["stations"][0]
    analyzed: list[dict[str, Any]] = []
    for index, path in enumerate(sample_files()[2:6]):
        response = await analyze_bytes(
            client, headers, station, path.read_bytes(), captured_at=_local(-1, 6 + index)
        )
        assert response.status_code == 201, response.text
        if response.json()["detection"]["boxes"]:
            analyzed.append(response.json())
        if len(analyzed) == 2:
            break
    assert len(analyzed) == 2, "need two real results with model boxes"
    target, other = analyzed
    detection = target["detection"]
    url = f"/api/v1/detections/{detection['id']}/confirm"

    async def state() -> tuple[Any, ...]:
        rows = await query(
            settings,
            "SELECT verification_status, verified_count FROM detections WHERE id = :id",
            id=int(detection["id"]),
        )
        return (
            rows[0]["verification_status"],
            rows[0]["verified_count"],
            await count(settings, "detection_boxes"),
            await count(settings, "activities"),
            await count(settings, "alerts"),
            await count(settings, "alert_events"),
            await count(settings, "notifications"),
        )

    before = await state()
    assert before[0] == "PENDING" and before[1] is None
    first = dict(detection["boxes"][0])
    missing = {k: v for k, v in first.items() if k != "source"}
    schema_invalid = [
        missing,  # missing source: never defaulted to MANUAL
        {**first, "source": None},
        {**first, "source": "AI"},
    ]
    for bad in schema_invalid:
        payload = confirm_payload(target, "VERIFIED")
        payload["boxes"][0] = bad
        response = await client.post(url, headers=headers, json=payload)
        assert response.status_code == 422, bad
        assert error_code(response) == "VALIDATION_ERROR", bad
    manual = {"x": 0.02, "y": 0.02, "w": 0.03, "h": 0.03, "source": "MANUAL", "confidence": None}
    business_invalid: list[tuple[str, Any]] = [
        ("VERIFIED", lambda b: [*b, dict(other["detection"]["boxes"][0])]),  # other detection
        ("VERIFIED", lambda b: [*b, dict(b[0])]),  # duplicate model box
        ("VERIFIED", lambda b: [{**b[0], "x": min(b[0]["x"] + 0.05, 0.9)}, *b[1:]]),
        ("VERIFIED", lambda b: [{**b[0], "confidence": 1.0}, *b[1:]]),
        ("ADJUSTED", lambda b: [*b, {**manual, "id": b[0]["id"]}]),  # manual posing as model
        ("ADJUSTED", lambda b: [*b, {**manual, "x": 0.99, "w": 0.05}]),  # outside the image
    ]
    for verification, adjust in business_invalid:
        response = await client.post(
            url, headers=headers, json=confirm_payload(target, verification, adjust=adjust)
        )
        assert response.status_code == 422, response.text
        assert error_code(response) == "INVALID_BOUNDING_BOX", response.text
    assert await state() == before  # no partial write, no alert/activity/notification

    def reject_first_add_one(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**boxes[0], "rejected": True}, *boxes[1:], manual]

    payload = confirm_payload(target, "ADJUSTED", adjust=reject_first_add_one)
    saved = await client.post(url, headers=headers, json=payload)
    assert saved.status_code == 200, saved.text
    raw = detection["rawCount"]
    result = saved.json()["detection"]
    assert result["rawCount"] == raw  # model output immutable
    assert result["verifiedCount"] == raw - 1 + 1  # each model box counted once
    rows = await query(
        settings,
        "SELECT source, count(*) AS n FROM detection_boxes WHERE detection_id = :id "
        "GROUP BY source ORDER BY source",
        id=int(detection["id"]),
    )
    assert rows == [{"source": "MANUAL", "n": 1}, {"source": "MODEL", "n": raw}]
    after = await state()
    retry = await client.post(url, headers=headers, json=payload)
    assert retry.status_code == 200 and retry.json()["unchanged"] is True
    assert await state() == after  # idempotent retry: no new activity or alert
