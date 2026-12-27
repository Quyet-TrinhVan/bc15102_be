"""BE-08 business modules — REAL_POSTGRESQL + REAL_MINIO, fake detector.

PostgreSQL and MinIO are the real agriguard-test services; every row, object,
notification and activity checked here is read back from them. Only the model is
replaced by a fake detector returning a chosen number of boxes, so the alert
engine can be driven to exact counts (the real model is exercised by
``tests/e2e/test_business_workflow_real.py``). Fails (not skips) when the stack is
unavailable.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from configs.database import Database
from configs.settings import Settings
from src.infrastructure.inference.yolo_engine import Detector, RawDetection, YoloInferenceEngine
from src.infrastructure.storage.minio_storage import MinioStorage
from tests.integration.detection_helpers import (
    analyze_bytes,
    confirm_payload,
    count,
    error_code,
    login,
    path_of,
    query,
    running_app,
    seed,
    station_ids,
    synthetic_jpeg,
    truncate,
)
from tests.integration.test_detection_faults_real import FakeDetector, FaultyStorage
from tests.support import real_settings

pytestmark = [pytest.mark.real_postgresql, pytest.mark.real_minio]

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2b2c0a70000000049454e44ae426082"
)


def boxes(n: int) -> list[RawDetection]:
    """``n`` small non-overlapping boxes inside a 160x120 synthetic image."""
    return [
        RawDetection(
            0, 0.8, 2 + (i % 10) * 15, 2 + (i // 10) * 15, 12 + (i % 10) * 15, 12 + (i // 10) * 15
        )
        for i in range(n)
    ]


@pytest.fixture(scope="module")
def checkpoint(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("fake-model-be08") / "v0" / "best.pt"
    path.parent.mkdir()
    path.write_bytes(b"dummy checkpoint for BE-08 business tests (never unpickled)")
    return path


@pytest.fixture
def settings(checkpoint: Path) -> Settings:
    return real_settings().model_copy(
        update={
            "AI_ENABLED": False,
            "AI_MODEL_PATH": str(checkpoint),
            "AI_MODEL_SHA256": hashlib.sha256(checkpoint.read_bytes()).hexdigest(),
            "AI_MAX_PENDING_REQUESTS": 8,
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
        inner: MinioStorage,
        settings: Settings,
    ) -> None:
        self.client = client
        self.h = headers
        self.stations = stations
        self.detector = detector
        self.storage = storage
        self.inner = inner
        self.settings = settings
        self._seed = 100

    async def observe(
        self,
        n: int,
        *,
        station: str | None = None,
        days_ago: float = 1,
        verification: str = "VERIFIED",
    ) -> dict[str, Any]:
        """Analyze a unique photo with ``n`` fake boxes, then confirm it."""
        analyzed = await self.analyze(n, station=station, days_ago=days_ago)
        response = await self.client.post(
            f"/api/v1/detections/{analyzed['detection']['id']}/confirm",
            headers=self.h["FARMER"],
            json=confirm_payload(analyzed, verification),
        )
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    async def analyze(
        self, n: int, *, station: str | None = None, days_ago: float = 1
    ) -> dict[str, Any]:
        self.detector.outputs = boxes(n)
        self._seed += 1
        captured = datetime.now(UTC).replace(microsecond=0) - timedelta(days=days_ago)
        response = await analyze_bytes(
            self.client,
            self.h["FARMER"],
            station or self.stations[0],
            synthetic_jpeg(self._seed),
            captured_at=captured,
        )
        assert response.status_code == 201, response.text
        body: dict[str, Any] = response.json()
        return body


@pytest.fixture
async def env(settings: Settings) -> AsyncIterator[Env]:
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
            yield Env(client, headers, stations, detector, storage, inner, settings)
    finally:
        await engine.close()
        inner.close()
        await truncate(settings)


def _as_detector(detector: FakeDetector) -> Detector:
    return detector


STATION_DEVICE_STATE = (
    "SELECT device_status, battery_percent, last_sync_at, sync_status FROM stations WHERE id = :s"
)


async def execute(settings: Settings, sql: str) -> None:
    """Run one committed statement against the isolated test database."""
    database = Database(settings, application_name="agriguard-pytest-execute")
    try:
        async with database.session() as session, session.begin():
            await session.execute(text(sql))
    finally:
        await database.dispose()


async def _alert_rows(settings: Settings) -> list[dict[str, Any]]:
    return await query(
        settings,
        "SELECT id, level, status, pest_count, detection_id, threshold_min_count"
        " FROM alerts ORDER BY id",
    )


# ============================================================== alert engine
async def test_alert_raised_escalated_never_auto_resolved(env: Env) -> None:
    settings = env.settings
    below = await env.observe(2, days_ago=6)  # NORMAL (< WATCH 5): no alert
    assert below["alert"] is None and below["record"]["riskLevel"] == "NORMAL"
    assert await count(settings, "alerts") == 0

    watch = await env.observe(5, days_ago=5)
    alert = watch["alert"]
    assert alert["level"] == "WATCH" and alert["status"] == "NEW" and alert["pestCount"] == 5
    assert alert["code"].startswith("CB-") and alert["detectionId"] == watch["detection"]["id"]
    assert alert["thresholdLabel"] == "5–6 con/bẫy" and alert["thresholdMinCount"] == 5
    assert [h["action"] for h in alert["history"]] == ["CREATED"]
    assert alert["history"][0]["byUserId"] is None  # system
    guidance = (alert["title"] + alert["message"]).lower()
    assert not any(word in guidance for word in ("thuốc", "liều", "phun", "ml/", "g/"))
    assert await count(settings, "notifications") == 1

    same = await env.observe(6, days_ago=4)  # still WATCH: nothing changes
    assert same["alert"] is None
    assert await count(settings, "alerts") == 1 and await count(settings, "notifications") == 1

    up = await env.observe(8, days_ago=3)  # CRITICAL: escalate the open alert in place
    assert up["alert"]["id"] == alert["id"] and up["alert"]["level"] == "CRITICAL"
    assert up["alert"]["pestCount"] == 8 and up["alert"]["detectionId"] == up["detection"]["id"]
    assert [h["action"] for h in up["alert"]["history"]] == ["CREATED", "UPDATED"]
    assert await count(settings, "alerts") == 1 and await count(settings, "notifications") == 2

    down = await env.observe(1, days_ago=2)  # count drops: no auto-resolve
    assert down["alert"] is None
    rows = await _alert_rows(settings)
    assert len(rows) == 1 and rows[0]["status"] == "NEW" and rows[0]["level"] == "CRITICAL"

    late = await env.observe(9, days_ago=10)  # late photo, older than the latest: ignored
    assert late["alert"] is None and late["record"]["riskLevel"] == "CRITICAL"
    rows = await _alert_rows(settings)
    assert len(rows) == 1 and rows[0]["level"] == "CRITICAL"
    assert all(row["level"] != "WARNING" for row in rows)  # 3 levels: never produced

    rejected = await env.observe(9, days_ago=0.5, verification="REJECTED")
    assert rejected["alert"] is None and rejected["record"] is None
    pending = await env.analyze(9, days_ago=0.4)
    assert pending["detection"]["verification"] == "PENDING"
    assert await count(settings, "alerts") == 1
    activities = await query(settings, "SELECT title FROM activities WHERE kind = 'ALERT'")
    assert len(activities) == 2  # raised + escalated (system activities)


async def test_resolved_alert_allows_a_new_episode_and_retry_is_idempotent(env: Env) -> None:
    first = await env.observe(5, days_ago=4)
    alert_id = first["alert"]["id"]
    tech = env.h["TECHNICIAN"]
    resolved = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status",
        headers=tech,
        json={"status": "RESOLVED", "note": "Đã kiểm tra thực địa"},
    )
    assert resolved.status_code == 200, resolved.text
    analyzed = await env.analyze(5, days_ago=3)
    payload = confirm_payload(analyzed, "VERIFIED")
    url = f"/api/v1/detections/{analyzed['detection']['id']}/confirm"
    created = await env.client.post(url, headers=env.h["FARMER"], json=payload)
    second = created.json()["alert"]
    assert second is not None and second["id"] != alert_id and second["status"] == "NEW"
    notifications = await count(env.settings, "notifications")
    events = await count(env.settings, "alert_events")
    retry = await env.client.post(url, headers=env.h["FARMER"], json=payload)
    assert retry.status_code == 200 and retry.json()["unchanged"] is True
    assert retry.json()["alert"]["id"] == second["id"]
    assert await count(env.settings, "alerts") == 2
    assert await count(env.settings, "notifications") == notifications
    assert await count(env.settings, "alert_events") == events
    # Reopening the first alert is refused while the station has another open alert.
    reopen = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status", headers=tech, json={"status": "IN_PROGRESS"}
    )
    assert reopen.status_code == 422 and error_code(reopen) == "INVALID_STATUS_TRANSITION"


async def test_concurrent_confirmations_raise_one_alert(env: Env) -> None:
    first = await env.analyze(4, days_ago=2)
    second = await env.analyze(5, days_ago=2)
    responses = await asyncio.gather(
        *(
            env.client.post(
                f"/api/v1/detections/{item['detection']['id']}/confirm",
                headers=env.h["FARMER"],
                json=confirm_payload(item, "VERIFIED"),
            )
            for item in (first, second)
        )
    )
    assert [r.status_code for r in responses] == [200, 200]
    assert await count(env.settings, "alerts") == 1
    open_alerts = await query(
        env.settings, "SELECT count(*) AS n FROM alerts WHERE status <> 'RESOLVED'"
    )
    assert open_alerts[0]["n"] == 1


async def test_concurrent_stations_get_distinct_alert_codes(env: Env) -> None:
    a = await env.analyze(7, station=env.stations[0], days_ago=1)
    b = await env.analyze(7, station=env.stations[1], days_ago=1)
    results = await asyncio.gather(
        *(
            env.client.post(
                f"/api/v1/detections/{item['detection']['id']}/confirm",
                headers=env.h["FARMER"],
                json=confirm_payload(item, "VERIFIED"),
            )
            for item in (a, b)
        )
    )
    codes = {r.json()["alert"]["code"] for r in results}
    assert len(codes) == 2 and all(r.json()["alert"]["level"] == "CRITICAL" for r in results)


async def test_invalid_thresholds_fail_confirmation_without_side_effects(env: Env) -> None:
    analyzed = await env.analyze(5, days_ago=1)
    await execute(env.settings, "DELETE FROM alert_thresholds WHERE level = 'CRITICAL'")
    response = await env.client.post(
        f"/api/v1/detections/{analyzed['detection']['id']}/confirm",
        headers=env.h["FARMER"],
        json=confirm_payload(analyzed, "VERIFIED"),
    )
    assert response.status_code == 503 and error_code(response) == "THRESHOLDS_NOT_CONFIGURED"
    row = await query(env.settings, "SELECT verification_status FROM detections")
    assert row[0]["verification_status"] == "PENDING"  # rolled back with the alert
    assert await count(env.settings, "alerts") == 0
    settings_response = await env.client.get("/api/v1/settings", headers=env.h["ADMIN"])
    assert settings_response.status_code == 200
    assert len(settings_response.json()["thresholds"]) == 2


async def test_min_alert_level_and_in_app_option_are_respected(env: Env) -> None:
    admin = env.h["ADMIN"]
    current = (await env.client.get("/api/v1/settings", headers=admin)).json()["notifications"]
    updated = await env.client.put(
        "/api/v1/settings/notifications",
        headers=admin,
        json={**current, "minAlertLevel": "WARNING", "inApp": False},
    )
    assert updated.status_code == 422  # the former middle level no longer exists
    updated = await env.client.put(
        "/api/v1/settings/notifications",
        headers=admin,
        json={**current, "minAlertLevel": "CRITICAL", "inApp": False},
    )
    assert updated.status_code == 200
    watch = await env.observe(6, days_ago=2)
    assert watch["alert"] is None  # WATCH < minimum CRITICAL
    critical = await env.observe(7, days_ago=1)
    assert critical["alert"]["level"] == "CRITICAL"
    assert await count(env.settings, "notifications") == 0  # in-app notifications off


# ============================================================== alert management
async def test_alert_list_detail_and_lifecycle(env: Env) -> None:
    raised = (await env.observe(7, days_ago=1))["alert"]
    alert_id = raised["id"]
    farmer, tech, admin = env.h["FARMER"], env.h["TECHNICIAN"], env.h["ADMIN"]

    rows = (await env.client.get("/api/v1/alerts", headers=farmer)).json()
    assert isinstance(rows, list) and rows[0]["id"] == alert_id
    assert rows[0]["stationCode"] and rows[0]["farmName"] and rows[0]["plotName"]
    for query_string, expected in (
        ("status=OPEN", 1),
        ("status=RESOLVED", 0),
        ("level=CRITICAL", 1),
        ("level=WATCH", 0),
        (f"stationId={env.stations[0]}", 1),
        (f"stationId={env.stations[1]}", 0),
        ("search=cp", 1),
        (f"from={date.today().isoformat()}&to={date.today().isoformat()}", 1),
        ("from=2020-01-01&to=2020-01-02", 0),
        ("assigneeId=usr_admin", 0),
    ):
        listed = await env.client.get(f"/api/v1/alerts?{query_string}", headers=farmer)
        assert listed.status_code == 200 and len(listed.json()) == expected, query_string
    bad = await env.client.get("/api/v1/alerts?from=2026-12-10&to=2026-12-01", headers=farmer)
    assert bad.status_code == 422
    counts = (await env.client.get("/api/v1/alerts/counts", headers=farmer)).json()
    assert counts["total"] == 1 and counts["open"] == 1 and counts["byLevel"]["CRITICAL"] == 1
    assert counts["byStatus"]["NEW"] == 1

    detail = (await env.client.get(f"/api/v1/alerts/{alert_id}", headers=farmer)).json()
    assert detail["alert"]["id"] == alert_id and detail["station"]["id"] == env.stations[0]
    assert detail["record"]["trapCount"] == 7 and detail["detection"]["count"] == 7
    assert detail["farm"] and detail["plot"] and detail["journals"] == []
    assert [r["trapCount"] for r in detail["recentRecords"]] == [7]
    image = await env.client.get(path_of(detail["image"]["imageRef"]))
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert (await env.client.get("/api/v1/alerts/999999", headers=farmer)).status_code == 404
    assert (await env.client.get("/api/v1/alerts/abc", headers=farmer)).status_code == 404
    assert (await env.client.get("/api/v1/alerts")).status_code == 401

    # Notification read state for the account that handles the alert.
    unread = (await env.client.get("/api/v1/notifications/unread-count", headers=farmer)).json()
    assert unread["unread"] == 1
    ack = await env.client.post(f"/api/v1/alerts/{alert_id}/acknowledge", headers=farmer)
    assert ack.status_code == 200 and ack.json()["status"] == "ACKNOWLEDGED"
    assert ack.json()["assigneeId"] == "usr_farmer" and ack.json()["acknowledgedAt"]
    unread = (await env.client.get("/api/v1/notifications/unread-count", headers=farmer)).json()
    assert unread["unread"] == 0
    again = await env.client.post(f"/api/v1/alerts/{alert_id}/acknowledge", headers=farmer)
    assert again.status_code == 422 and error_code(again) == "INVALID_STATUS_TRANSITION"

    denied = await env.client.post(
        f"/api/v1/alerts/{alert_id}/assign", headers=farmer, json={"userId": "usr_technician"}
    )
    assert denied.status_code == 403
    invalid = await env.client.post(
        f"/api/v1/alerts/{alert_id}/assign", headers=tech, json={"userId": "usr_nobody"}
    )
    assert invalid.status_code == 422 and error_code(invalid) == "INVALID_ASSIGNEE"
    assigned = await env.client.post(
        f"/api/v1/alerts/{alert_id}/assign", headers=tech, json={"userId": "usr_technician"}
    )
    assert assigned.status_code == 200 and assigned.json()["assigneeId"] == "usr_technician"

    note_empty = await env.client.post(
        f"/api/v1/alerts/{alert_id}/notes", headers=tech, json={"note": "  "}
    )
    assert note_empty.status_code == 422
    noted = await env.client.post(
        f"/api/v1/alerts/{alert_id}/notes", headers=tech, json={"note": "Kiểm tra lộc non lô A"}
    )
    assert noted.status_code == 200 and noted.json()["history"][-1]["action"] == "NOTE"

    progress = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status", headers=tech, json={"status": "IN_PROGRESS"}
    )
    assert progress.status_code == 200 and progress.json()["status"] == "IN_PROGRESS"
    back = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status", headers=tech, json={"status": "ACKNOWLEDGED"}
    )
    assert back.status_code == 422 and error_code(back) == "INVALID_STATUS_TRANSITION"
    no_note = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status", headers=tech, json={"status": "RESOLVED"}
    )
    assert no_note.status_code == 422 and error_code(no_note) == "RESOLUTION_NOTE_REQUIRED"
    done = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status",
        headers=admin,
        json={"status": "RESOLVED", "note": "Mật độ giảm sau kiểm tra"},
    )
    assert done.status_code == 200 and done.json()["resolvedAt"]
    assert done.json()["resolutionNote"] == "Mật độ giảm sau kiểm tra"
    reopened = await env.client.post(
        f"/api/v1/alerts/{alert_id}/status", headers=tech, json={"status": "IN_PROGRESS"}
    )
    assert reopened.status_code == 200 and reopened.json()["resolvedAt"] is None

    events = await query(
        env.settings,
        "SELECT action, actor_id FROM alert_events WHERE alert_id = :a ORDER BY id",
        a=int(alert_id),
    )
    assert [e["action"] for e in events] == [
        "CREATED",
        "ACKNOWLEDGED",
        "ASSIGNED",
        "NOTE",
        "STATUS_CHANGED",
        "STATUS_CHANGED",
        "STATUS_CHANGED",
    ]
    assert events[0]["actor_id"] is None and events[1]["actor_id"] == "usr_farmer"
    kinds = await query(env.settings, "SELECT kind FROM notifications ORDER BY id")
    assert len(kinds) == 3  # raised, assigned, resolved
    assert await count(env.settings, "alerts") == 1  # never deleted


async def test_alert_attachments_are_validated_stored_and_compensated(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    alert_id = (await env.observe(5, days_ago=1))["alert"]["id"]
    farmer = env.h["FARMER"]
    url = f"/api/v1/alerts/{alert_id}/attachments"

    html = await env.client.post(
        url,
        headers=farmer,
        files={"file": ("x.jpg", b"<html><script>alert(1)</script></html>", "image/jpeg")},
    )
    assert html.status_code in (415, 422)
    json_body = await env.client.post(
        url, headers=farmer, json={"name": "a", "dataUrl": "data:image/png;base64,AA"}
    )
    assert json_body.status_code == 422
    assert await count(env.settings, "attachments") == 0

    added = await env.client.post(
        url, headers=farmer, files={"file": ("../../ảnh bẫy.png", PNG_1PX, "image/png")}
    )
    assert added.status_code == 200, added.text
    attachment = added.json()["attachments"][0]
    assert attachment["name"] == "ảnh bẫy.png" and attachment["url"] == attachment["dataUrl"]
    assert added.json()["history"][-1]["action"] == "ATTACHMENT"
    row = (
        await query(env.settings, "SELECT bucket, object_key, sha256, size_bytes FROM attachments")
    )[0]
    assert row["bucket"] == env.settings.MINIO_BUCKET_ORIGINALS
    assert row["object_key"].startswith("attachments/") and "ảnh" not in row["object_key"]
    assert await env.inner.get_bytes(row["bucket"], row["object_key"]) == PNG_1PX
    served = await env.client.get(path_of(attachment["url"]))
    assert served.status_code == 200 and served.content == PNG_1PX
    assert (
        served.headers["content-type"] == "image/png"
        and served.headers["content-disposition"] == "inline"
    )

    # Database failure after the upload: the object is removed again.
    import src.modules.alerts.service as alert_service

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(alert_service, "attachment_row", broken)
    env.storage.deleted.clear()
    failed = await env.client.post(
        url, headers=farmer, files={"file": ("b.png", PNG_1PX, "image/png")}
    )
    assert failed.status_code == 500
    monkeypatch.undo()
    assert len(env.storage.deleted) == 1
    bucket, key = env.storage.deleted[0]
    assert key.startswith("attachments/") and not await env.inner.object_exists(bucket, key)
    assert await count(env.settings, "attachments") == 1

    for index in range(5):
        ok = await env.client.post(
            url, headers=farmer, files={"file": (f"{index}.png", PNG_1PX, "image/png")}
        )
        assert ok.status_code == 200
    env.storage.deleted.clear()
    limit = await env.client.post(
        url, headers=farmer, files={"file": ("7.png", PNG_1PX, "image/png")}
    )
    assert limit.status_code == 409 and error_code(limit) == "ATTACHMENT_LIMIT_REACHED"
    assert len(env.storage.deleted) == 1  # the 7th upload was removed again
    assert await count(env.settings, "attachments") == 6


# ============================================================== journals
async def test_journals_crud_cross_farm_and_alert_link(env: Env) -> None:
    alert_id = (await env.observe(5, days_ago=1))["alert"]["id"]
    farmer, tech, admin = env.h["FARMER"], env.h["TECHNICIAN"], env.h["ADMIN"]
    station = (await env.client.get(f"/api/v1/stations/{env.stations[0]}", headers=farmer)).json()
    farm_id, plot_id = station["station"]["farmId"], station["station"]["plotId"]
    base = {
        "title": "Kiểm tra lộc non",
        "type": "PEST_INSPECTION",
        "farmId": farm_id,
        "plotId": plot_id,
        "stationId": env.stations[0],
        "performedAt": datetime.now(UTC).isoformat(),
        "performedBy": "Nguyễn Văn Kỹ Thuật",
        "content": "Quan sát 10 cây quanh trạm",
        "alertId": alert_id,
        "outcome": "FOLLOW_UP",
        "resultNote": "Có rầy non",
        "attachments": [],
    }
    created = await env.client.post("/api/v1/journals", headers=farmer, json=base)
    assert created.status_code == 201, created.text
    journal = created.json()
    assert journal["code"].startswith("NK-") and journal["createdBy"] == "usr_farmer"
    detail = (await env.client.get(f"/api/v1/alerts/{alert_id}", headers=farmer)).json()
    assert detail["alert"]["journalIds"] == [journal["id"]]
    assert detail["alert"]["history"][-1]["action"] == "JOURNAL_LINKED"
    assert [j["id"] for j in detail["journals"]] == [journal["id"]]

    farm2 = await env.client.post(
        "/api/v1/farms",
        headers=admin,
        json={"code": "VUON-2", "name": "Vườn thứ hai", "areaHa": 1.5, "lat": 10.3, "lng": 105.6},
    )
    assert farm2.status_code == 201, farm2.text
    other = farm2.json()["id"]
    for field, overrides in (
        ("stationId", {"farmId": other, "plotId": None}),
        ("plotId", {"farmId": other, "stationId": None, "alertId": None}),
        ("alertId", {"farmId": other, "plotId": None, "stationId": None}),
    ):
        cross = await env.client.post(
            "/api/v1/journals", headers=farmer, json={**base, **overrides}
        )
        assert cross.status_code == 422, (field, cross.text)
        assert cross.json()["errors"].get(field), field
    inline = await env.client.post(
        "/api/v1/journals",
        headers=farmer,
        json={**base, "attachments": [{"name": "a", "dataUrl": "data:,"}]},
    )
    assert inline.status_code == 422

    listed = await env.client.get(
        f"/api/v1/journals?alertId={alert_id}&search=loc non", headers=farmer
    )
    assert [j["id"] for j in listed.json()] == [journal["id"]]
    assert (await env.client.get("/api/v1/journals?type=OTHER", headers=farmer)).json() == []
    updated = await env.client.put(
        f"/api/v1/journals/{journal['id']}", headers=tech, json={**base, "outcome": "COMPLETED"}
    )
    assert updated.status_code == 200 and updated.json()["outcome"] == "COMPLETED"

    photo = await env.client.post(
        f"/api/v1/journals/{journal['id']}/attachments",
        headers=tech,
        files={"file": ("cay.png", PNG_1PX, "image/png")},
    )
    assert photo.status_code == 201, photo.text
    key = (await query(env.settings, "SELECT object_key FROM attachments"))[0]["object_key"]
    removed = await env.client.delete(
        f"/api/v1/journals/{journal['id']}/attachments/{photo.json()['id']}", headers=tech
    )
    assert removed.status_code == 204
    assert not await env.inner.object_exists(env.settings.MINIO_BUCKET_ORIGINALS, key)

    assert (
        await env.client.delete(f"/api/v1/journals/{journal['id']}", headers=tech)
    ).status_code == 403
    assert (
        await env.client.delete(f"/api/v1/journals/{journal['id']}", headers=farmer)
    ).status_code == 204
    assert (
        await env.client.get(f"/api/v1/journals/{journal['id']}", headers=farmer)
    ).status_code == 404
    kinds = await query(env.settings, "SELECT count(*) AS n FROM activities WHERE kind = 'JOURNAL'")
    assert kinds[0]["n"] >= 5


async def test_trap_replacement_journal_reuses_trap_session_lifecycle(env: Env) -> None:
    farmer = env.h["FARMER"]
    station_id = env.stations[1]
    snapshot = (await env.client.get(f"/api/v1/stations/{station_id}", headers=farmer)).json()
    old_session = snapshot["currentSession"]["id"]
    payload = {
        "title": "Thay tấm bẫy định kỳ",
        "type": "TRAP_REPLACEMENT",
        "farmId": snapshot["station"]["farmId"],
        "stationId": station_id,
        "performedAt": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        "performedBy": "Kỹ thuật viên",
        "outcome": "COMPLETED",
    }
    missing_station = await env.client.post(
        "/api/v1/journals", headers=farmer, json={**payload, "stationId": None}
    )
    assert missing_station.status_code == 422
    created = await env.client.post("/api/v1/journals", headers=farmer, json=payload)
    assert created.status_code == 201, created.text
    journal = created.json()
    sessions = await query(
        env.settings,
        "SELECT id, status FROM trap_sessions WHERE station_id = :s ORDER BY id",
        s=int(station_id),
    )
    assert [r["status"] for r in sessions] == ["CLOSED", "ACTIVE"]
    assert (
        str(sessions[1]["id"]) == journal["trapSessionId"] and str(sessions[0]["id"]) == old_session
    )
    locked = await env.client.put(
        f"/api/v1/journals/{journal['id']}", headers=farmer, json={**payload, "type": "OTHER"}
    )
    assert locked.status_code == 422 and error_code(locked) == "JOURNAL_TYPE_LOCKED"
    deleted = await env.client.delete(f"/api/v1/journals/{journal['id']}", headers=farmer)
    assert deleted.status_code == 204
    sessions = await query(
        env.settings,
        "SELECT id, status, ended_at FROM trap_sessions WHERE station_id = :s",
        s=int(station_id),
    )
    assert (
        len(sessions) == 1 and sessions[0]["status"] == "ACTIVE" and sessions[0]["ended_at"] is None
    )

    again = (await env.client.post("/api/v1/journals", headers=farmer, json=payload)).json()
    await env.observe(2, station=station_id, days_ago=0.01)
    blocked = await env.client.delete(f"/api/v1/journals/{again['id']}", headers=farmer)
    assert blocked.status_code == 409 and error_code(blocked) == "TRAP_SESSION_HAS_IMAGES"
    active = await query(
        env.settings,
        "SELECT count(*) AS n FROM trap_sessions WHERE station_id = :s AND status = 'ACTIVE'",
        s=int(station_id),
    )
    assert active[0]["n"] == 1


async def test_trap_replacement_journal_after_a_fresh_photo(env: Env) -> None:
    """BE-10A FIX-03 (AC-69): replacing right after a verified photo. A time before
    that photo is a 422 that changes nothing; a valid one closes the session exactly
    at the new start, keeps history in the old session and never double-submits."""
    farmer = env.h["FARMER"]
    station_id = env.stations[0]
    observed = await env.observe(3, station=station_id, days_ago=0.0001)
    captured = datetime.fromisoformat(observed["record"]["capturedAt"])
    snapshot = (await env.client.get(f"/api/v1/stations/{station_id}", headers=farmer)).json()
    assert snapshot["hasCurrentData"] is True
    old_session = snapshot["currentSession"]["id"]
    payload = {
        "title": "Thay tấm bẫy sau lần chụp",
        "type": "TRAP_REPLACEMENT",
        "farmId": snapshot["station"]["farmId"],
        "stationId": station_id,
        "performedBy": "Kỹ thuật viên",
        "outcome": "COMPLETED",
        "attachments": [],
    }

    async def state() -> tuple[Any, ...]:
        return (
            await query(
                env.settings,
                "SELECT id, status, started_at, ended_at FROM trap_sessions"
                " WHERE station_id = :s ORDER BY id",
                s=int(station_id),
            ),
            await count(env.settings, "journals"),
            await count(env.settings, "activities"),
            await count(env.settings, "detection_boxes"),
            await _alert_rows(env.settings),
        )

    before = await state()
    too_early = await env.client.post(
        "/api/v1/journals",
        headers=farmer,
        json={**payload, "performedAt": (captured - timedelta(seconds=1)).isoformat()},
    )
    assert too_early.status_code == 422 and error_code(too_early) == "INVALID_TRAP_SESSION_TIME"
    assert await state() == before  # no partial write

    at = datetime.now(UTC)
    created = await env.client.post(
        "/api/v1/journals", headers=farmer, json={**payload, "performedAt": at.isoformat()}
    )
    assert created.status_code == 201, created.text
    journal = created.json()
    sessions = await query(
        env.settings,
        "SELECT id, status, started_at, ended_at FROM trap_sessions"
        " WHERE station_id = :s ORDER BY id",
        s=int(station_id),
    )
    old, new = sessions
    assert (str(old["id"]), old["status"], new["status"]) == (old_session, "CLOSED", "ACTIVE")
    assert old["ended_at"] == new["started_at"] == at  # no gap, no overlap
    assert str(new["id"]) == journal["trapSessionId"] and journal["type"] == "TRAP_REPLACEMENT"
    detection_session = await query(
        env.settings,
        "SELECT i.trap_session_id FROM detections d JOIN trap_images i ON i.id = d.trap_image_id"
        " WHERE d.id = :d",
        d=int(observed["detection"]["id"]),
    )
    assert detection_session == [{"trap_session_id": old["id"]}]  # history stays put
    assert await count(env.settings, "detection_boxes") == before[3]
    assert await _alert_rows(env.settings) == before[4]

    # Same submission again (double click / retry): rejected, no second journal or session.
    duplicate = await env.client.post(
        "/api/v1/journals", headers=farmer, json={**payload, "performedAt": at.isoformat()}
    )
    assert duplicate.status_code == 422 and error_code(duplicate) == "INVALID_TRAP_SESSION_TIME"
    assert await count(env.settings, "journals") == 1
    active = await query(
        env.settings,
        "SELECT count(*) AS n FROM trap_sessions WHERE station_id = :s AND status = 'ACTIVE'",
        s=int(station_id),
    )
    assert active[0]["n"] == 1

    # New session without a photo: no current data (not a zero); history still readable.
    after = (await env.client.get(f"/api/v1/stations/{station_id}", headers=farmer)).json()
    assert after["currentSession"]["id"] == journal["trapSessionId"]
    assert after["hasCurrentData"] is False
    assert after["latestRecord"]["detectionId"] == observed["detection"]["id"]
    records = (await env.client.get("/api/v1/monitoring/records", headers=farmer)).json()
    assert observed["detection"]["id"] in {r["detectionId"] for r in records}

    # Locked fields: the exact stored time is accepted, a shifted one is not.
    stored_at = journal["performedAt"]
    shifted = await env.client.put(
        f"/api/v1/journals/{journal['id']}",
        headers=farmer,
        json={**payload, "performedAt": (at + timedelta(seconds=1)).isoformat()},
    )
    assert shifted.status_code == 422 and error_code(shifted) == "JOURNAL_TYPE_LOCKED"
    edited = await env.client.put(
        f"/api/v1/journals/{journal['id']}",
        headers=farmer,
        json={**payload, "performedAt": stored_at, "content": "Đã thay tấm mới"},
    )
    assert edited.status_code == 200, edited.text

    # A photo in the new session belongs to it; the replacement can no longer be undone.
    # (analyze() truncates capturedAt to the second: wait so it is after the replacement;
    # a photo captured before it would correctly belong to the old session.)
    await asyncio.sleep(1.1)
    fresh = await env.observe(1, station=station_id, days_ago=0)
    assert fresh["record"]["trapSessionId"] == journal["trapSessionId"]
    sessions_before_delete = await state()
    blocked = await env.client.delete(f"/api/v1/journals/{journal['id']}", headers=farmer)
    assert blocked.status_code == 409 and error_code(blocked) == "TRAP_SESSION_HAS_IMAGES"
    assert await state() == sessions_before_delete


# ============================================================== maintenance
async def test_maintenance_records_never_touch_device_state(env: Env) -> None:
    station_id = env.stations[0]
    before = await query(
        env.settings,
        STATION_DEVICE_STATE,
        s=int(station_id),
    )
    body = {
        "stationId": station_id,
        "type": "BATTERY",
        "title": "Thay pin dự phòng",
        "description": "Kiểm tra nguồn",
        "performedAt": datetime.now(UTC).isoformat(),
        "performedBy": "Kỹ thuật viên",
        "result": "OK",
    }
    url = f"/api/v1/stations/{station_id}/maintenance"
    assert (await env.client.post(url, headers=env.h["FARMER"], json=body)).status_code == 403
    mismatch = await env.client.post(
        url, headers=env.h["TECHNICIAN"], json={**body, "stationId": env.stations[1]}
    )
    assert mismatch.status_code == 422
    future = await env.client.post(
        url,
        headers=env.h["TECHNICIAN"],
        json={**body, "performedAt": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
    )
    assert future.status_code == 422
    created = await env.client.post(url, headers=env.h["TECHNICIAN"], json=body)
    assert created.status_code == 201, created.text
    record = created.json()
    listed = (await env.client.get(url, headers=env.h["FARMER"])).json()
    assert [r["id"] for r in listed] == [record["id"]]
    after = await query(
        env.settings,
        STATION_DEVICE_STATE,
        s=int(station_id),
    )
    assert after == before
    assert (
        await env.client.get("/api/v1/stations/999999/maintenance", headers=env.h["FARMER"])
    ).status_code == 404
    assert (
        await env.client.delete(f"/api/v1/maintenance/{record['id']}", headers=env.h["FARMER"])
    ).status_code == 403
    assert (
        await env.client.delete(f"/api/v1/maintenance/{record['id']}", headers=env.h["TECHNICIAN"])
    ).status_code == 204
    assert (
        await env.client.delete(f"/api/v1/maintenance/{record['id']}", headers=env.h["TECHNICIAN"])
    ).status_code == 404
    kinds = await query(
        env.settings, "SELECT count(*) AS n FROM activities WHERE kind = 'MAINTENANCE'"
    )
    assert kinds[0]["n"] == 2


# ============================================================== settings
async def test_settings_permissions_validation_and_history(env: Env) -> None:
    raised = (await env.observe(6, days_ago=1))["alert"]
    admin, tech, farmer = env.h["ADMIN"], env.h["TECHNICIAN"], env.h["FARMER"]
    current = (await env.client.get("/api/v1/settings", headers=farmer)).json()
    assert [t["minCount"] for t in current["thresholds"]] == [0, 5, 7]
    assert [t["level"] for t in current["thresholds"]] == ["NORMAL", "WATCH", "CRITICAL"]
    assert current["thresholdsDemoDefault"] is True
    text = str(current)
    for secret_key in ("PASSWORD", "SECRET", "/Users", "minio", "postgres"):
        assert secret_key not in text
    thresholds = current["thresholds"]

    def with_counts(*values: int) -> list[dict[str, Any]]:
        return [{**t, "minCount": v} for t, v in zip(thresholds, values, strict=True)]

    url = "/api/v1/settings/thresholds"
    assert (
        await env.client.put(url, headers=tech, json={"thresholds": with_counts(0, 2, 6)})
    ).status_code == 403
    four_levels = [*with_counts(0, 2, 6), {**thresholds[1], "level": "WARNING", "minCount": 4}]
    for bad in (
        with_counts(1, 2, 6),
        with_counts(0, 6, 6),
        with_counts(0, 7, 6),
        with_counts(0, 2, 6)[:2],
        four_levels,  # the former 4-level set is refused
    ):
        response = await env.client.put(url, headers=admin, json={"thresholds": bad})
        assert response.status_code == 422 and error_code(response) == "INVALID_THRESHOLDS"
    dup = with_counts(0, 2, 6)
    dup[2] = {**dup[2], "level": "WATCH"}
    assert (await env.client.put(url, headers=admin, json={"thresholds": dup})).status_code == 422
    unchanged = await query(
        env.settings, "SELECT min_count FROM alert_thresholds ORDER BY min_count"
    )
    assert [r["min_count"] for r in unchanged] == [0, 5, 7]

    # A database seeded before the 3-level change still holds a WARNING row: it is
    # ignored when read and removed by the next save.
    await execute(
        env.settings,
        "INSERT INTO alert_thresholds"
        " (level, label, min_count, description, updated_by, updated_at)"
        " VALUES ('WARNING', 'Cảnh báo', 6, '', 'legacy', now())",
    )
    legacy = (await env.client.get("/api/v1/settings", headers=farmer)).json()
    assert [t["level"] for t in legacy["thresholds"]] == ["NORMAL", "WATCH", "CRITICAL"]

    ok = await env.client.put(url, headers=admin, json={"thresholds": with_counts(0, 2, 6)})
    assert ok.status_code == 200 and [t["minCount"] for t in ok.json()["thresholds"]] == [0, 2, 6]
    stored = await query(env.settings, "SELECT level FROM alert_thresholds ORDER BY min_count")
    assert [r["level"] for r in stored] == ["NORMAL", "WATCH", "CRITICAL"]
    snapshot = await query(
        env.settings, "SELECT level, pest_count, threshold_min_count FROM alerts"
    )
    assert snapshot == [{"level": "WATCH", "pest_count": 6, "threshold_min_count": 5}]  # unchanged
    alert_view = (await env.client.get(f"/api/v1/alerts/{raised['id']}", headers=farmer)).json()
    assert alert_view["alert"]["level"] == "WATCH"
    assert alert_view["record"]["riskLevel"] == "CRITICAL"  # observations use current thresholds

    schedule = {
        "defaultCaptureTimes": ["17:00", "06:30"],
        "defaultFrequency": "TWICE_DAILY",
        "trapReplacementDays": 10,
        "syncReminderHours": 12,
    }
    assert (
        await env.client.put("/api/v1/settings/schedule", headers=tech, json=schedule)
    ).status_code == 403
    saved = await env.client.put("/api/v1/settings/schedule", headers=admin, json=schedule)
    assert saved.status_code == 200
    assert saved.json()["schedule"]["defaultCaptureTimes"] == ["06:30", "17:00"]
    empty = await env.client.put(
        "/api/v1/settings/schedule", headers=admin, json={**schedule, "defaultCaptureTimes": []}
    )
    assert empty.status_code == 422
    notif = current["notifications"]
    assert (
        await env.client.put("/api/v1/settings/notifications", headers=farmer, json=notif)
    ).status_code == 403
    assert (
        await env.client.put("/api/v1/settings/notifications", headers=admin, json=notif)
    ).status_code == 200
    # Station schedules stay a TECHNICIAN task (station configuration).
    config = (
        await env.client.get(f"/api/v1/stations/{env.stations[0]}/configuration", headers=tech)
    ).json()
    config_body = {k: v for k, v in config.items() if k not in ("id", "stationId", "updatedAt")}
    station_update = await env.client.put(
        f"/api/v1/stations/{env.stations[0]}/configuration",
        headers=tech,
        json={**config_body, "captureTimes": ["07:00"]},
    )
    assert station_update.status_code == 200
    activities = await query(env.settings, "SELECT title FROM activities WHERE kind = 'SYSTEM'")
    assert len(activities) == 3
    assert (await env.client.get("/api/v1/settings/storage", headers=admin)).status_code in (
        404,
        405,
    )


# ============================================================== notifications
async def test_notification_read_state_is_per_account(env: Env) -> None:
    await env.observe(5, days_ago=2)  # raised (WATCH)
    await env.observe(7, days_ago=1)  # escalated (CRITICAL)
    farmer, tech = env.h["FARMER"], env.h["TECHNICIAN"]
    listed = (await env.client.get("/api/v1/notifications", headers=farmer)).json()
    assert len(listed) == 2 and all(n["read"] is False for n in listed)
    assert all(n["link"].startswith("/alerts/") and n["kind"] == "ALERT" for n in listed)
    first = listed[0]["id"]
    for _ in range(2):  # idempotent
        assert (
            await env.client.post(f"/api/v1/notifications/{first}/read", headers=farmer)
        ).status_code == 204
    assert (
        await env.client.post("/api/v1/notifications/999999/read", headers=farmer)
    ).status_code == 404
    farmer_unread = (
        await env.client.get("/api/v1/notifications/unread-count", headers=farmer)
    ).json()
    tech_unread = (await env.client.get("/api/v1/notifications/unread-count", headers=tech)).json()
    assert farmer_unread == {"unread": 1} and tech_unread == {"unread": 2}
    assert (
        await env.client.post("/api/v1/notifications/read-all", headers=tech)
    ).status_code == 204
    assert (await env.client.get("/api/v1/notifications/unread-count", headers=tech)).json() == {
        "unread": 0
    }
    assert (await env.client.get("/api/v1/notifications/unread-count", headers=farmer)).json() == {
        "unread": 1
    }
    reads = await query(
        env.settings,
        "SELECT actor_id, count(*) AS n FROM notification_reads"
        " GROUP BY actor_id ORDER BY actor_id",
    )
    assert reads == [{"actor_id": "usr_farmer", "n": 1}, {"actor_id": "usr_technician", "n": 2}]
    assert (await env.client.post("/api/v1/notifications/read-all")).status_code == 401


# ============================================================== dashboard, snapshots, activities
async def test_dashboard_snapshots_and_activities_use_real_data(env: Env) -> None:
    farmer = env.h["FARMER"]
    empty = (await env.client.get(f"/api/v1/stations/{env.stations[1]}", headers=farmer)).json()
    assert empty["latestRecord"] is None and empty["latestImage"] is None
    assert empty["latestCount"] == 0 and empty["hasCurrentData"] is False

    verified = await env.observe(7, days_ago=2)
    await env.observe(9, days_ago=1, verification="REJECTED")
    await env.analyze(9, days_ago=0.5)  # PENDING
    snap = (await env.client.get(f"/api/v1/stations/{env.stations[0]}", headers=farmer)).json()
    assert snap["latestRecord"]["detectionId"] == verified["detection"]["id"]
    assert snap["latestRecord"]["trapCount"] == 7 and snap["latestCount"] == 7
    assert snap["hasCurrentData"] is True and snap["riskLevel"] == "CRITICAL"
    assert snap["latestImage"]["detectionId"] == verified["detection"]["id"]
    photo = await env.client.get(path_of(snap["latestImage"]["imageRef"]))
    assert photo.status_code == 200
    listed = (await env.client.get("/api/v1/stations", headers=farmer)).json()
    assert {s["station"]["id"]: s["latestRecord"] is not None for s in listed} == {
        env.stations[0]: True,
        env.stations[1]: False,
    }

    summary = (await env.client.get("/api/v1/monitoring/summary", headers=farmer)).json()
    assert summary["openAlerts"] == 1 and summary["newAlerts"] == 1
    assert summary["stationsWithAlert"] == 1 and summary["latestTotalCount"] == 7
    assert summary["stationsWithData"] == 1
    farms = (await env.client.get("/api/v1/farms", headers=farmer)).json()
    assert farms[0]["openAlerts"] == 1

    activities = (await env.client.get("/api/v1/activities?limit=50", headers=farmer)).json()
    kinds = {a["kind"] for a in activities}
    assert {"DETECTION", "ALERT"} <= kinds
    dump = str(activities)
    assert "Bearer" not in dump and "v1." not in dump and "password" not in dump.lower()


# ============================================================== reports
async def test_reports_preview_generate_download_delete(env: Env) -> None:
    await env.observe(7, days_ago=1)
    farmer, tech = env.h["FARMER"], env.h["TECHNICIAN"]
    today = datetime.now(UTC).date()
    params = {
        "type": "OVERVIEW",
        "from": (today - timedelta(days=7)).isoformat(),
        "to": today.isoformat(),
    }

    preview = await env.client.post("/api/v1/reports/preview", headers=farmer, json=params)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["report"]["code"] == "XEM-TRUOC" and await count(env.settings, "reports") == 0
    assert data["params"] == {**params, "farmId": None, "plotId": None, "stationId": None}
    kpis = {k["label"]: k["value"] for k in data["kpis"]}
    assert kpis["Rầy trên bẫy hiện tại"] == "7" and kpis["Cảnh báo phát sinh"] == "1"
    assert any("DEMO_DEFAULT" in d for d in data["disclaimer"])
    assert data["chart"]["kind"] == "line"

    for report_type in ("PEST_MONITORING", "STATION_ACTIVITY", "ALERTS", "JOURNALS"):
        other = await env.client.post(
            "/api/v1/reports/preview", headers=farmer, json={**params, "type": report_type}
        )
        assert other.status_code == 200, (report_type, other.text)
        assert other.json()["table"]["columns"]
    pest = (
        await env.client.post(
            "/api/v1/reports/preview", headers=farmer, json={**params, "type": "PEST_MONITORING"}
        )
    ).json()
    assert [row["trap"] for row in pest["table"]["rows"]] == [7]
    bad = await env.client.post(
        "/api/v1/reports/preview",
        headers=farmer,
        json={**params, "from": "2026-12-20", "to": "2026-12-01"},
    )
    assert bad.status_code == 422
    empty = await env.client.post(
        "/api/v1/reports/preview",
        headers=farmer,
        json={**params, "from": "2020-01-01", "to": "2020-01-31"},
    )
    assert empty.status_code == 200 and empty.json()["table"]["rows"][0]["records"] == 0

    created = await env.client.post("/api/v1/reports", headers=tech, json=params)
    assert created.status_code == 201, created.text
    report = created.json()["report"]
    assert report["code"].startswith("BC-") and report["createdBy"] == "usr_technician"
    assert report["file"]["downloadPath"] == f"/api/v1/reports/{report['id']}/download"
    key = f"reports/{report['id']}/{report['code']}.csv"
    stored = await env.inner.get_bytes(env.settings.MINIO_BUCKET_REPORTS, key)
    assert stored.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(stored.decode("utf-8-sig"))))
    assert ["Mã báo cáo", report["code"]] in rows
    labels = [row[0] for row in rows if row]
    for label in ("Người tạo", "Phạm vi", "Kỳ báo cáo", "Thời điểm tạo"):
        assert any(label in cell for cell in labels), label
    assert any("DEMO_DEFAULT" in cell for row in rows for cell in row)

    download = await env.client.get(report["file"]["downloadPath"], headers=farmer)
    assert download.status_code == 200 and download.content == stored
    assert download.headers["content-type"] == "text/csv; charset=utf-8"
    assert download.headers["content-disposition"].startswith("attachment; filename=")
    # BE-10A FIX-02: a cross-origin browser may read the file name (no wildcard).
    origin = env.settings.CORS_ALLOWED_ORIGINS[0]
    cross = await env.client.get(
        report["file"]["downloadPath"], headers={**farmer, "Origin": origin}
    )
    assert cross.status_code == 200 and cross.content == stored
    assert cross.headers["access-control-allow-origin"] == origin
    exposed = {h.strip().lower() for h in cross.headers["access-control-expose-headers"].split(",")}
    assert {"content-disposition", "x-request-id"} <= exposed
    assert "filename*=UTF-8''" in cross.headers["content-disposition"]
    assert (await env.client.get(report["file"]["downloadPath"])).status_code == 401
    anonymous = await env.client.get(report["file"]["downloadPath"], headers={"Origin": origin})
    assert anonymous.status_code == 401
    listed = (await env.client.get("/api/v1/reports", headers=farmer)).json()
    assert [r["id"] for r in listed] == [report["id"]]
    reopened = await env.client.get(f"/api/v1/reports/{report['id']}", headers=farmer)
    assert reopened.status_code == 200 and reopened.json()["report"]["code"] == report["code"]

    assert (
        await env.client.delete(f"/api/v1/reports/{report['id']}", headers=farmer)
    ).status_code == 204
    assert not await env.inner.object_exists(env.settings.MINIO_BUCKET_REPORTS, key)
    assert (
        await env.client.get(f"/api/v1/reports/{report['id']}/download", headers=farmer)
    ).status_code == 404


async def test_report_storage_and_database_failures(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    farmer = env.h["FARMER"]
    params = {"type": "ALERTS", "from": "2026-12-01", "to": "2026-12-19"}
    env.storage.fail_put = env.settings.MINIO_BUCKET_REPORTS
    failed = await env.client.post("/api/v1/reports", headers=farmer, json=params)
    assert failed.status_code == 503 and error_code(failed) == "STORAGE_UNAVAILABLE"
    assert await count(env.settings, "reports") == 0
    env.storage.fail_put = None

    import src.modules.reports.service as report_service

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(report_service, "new_activity", broken)
    env.storage.deleted.clear()
    db_failed = await env.client.post("/api/v1/reports", headers=farmer, json=params)
    assert db_failed.status_code == 500
    monkeypatch.undo()
    assert await count(env.settings, "reports") == 0
    assert len(env.storage.deleted) == 1
    bucket, key = env.storage.deleted[0]
    assert bucket == env.settings.MINIO_BUCKET_REPORTS and key.startswith("reports/")
    assert not await env.inner.object_exists(bucket, key)
