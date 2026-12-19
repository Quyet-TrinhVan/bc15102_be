"""REAL_HTTP + REAL_MODEL: the BE-08 business workflow over a real uvicorn process.

agriguard-test stack only (.env.test). The demo seed and the sample import run as
real subprocesses; the server loads the real checkpoint (``AI_ENABLED=true``).
Workflow: login → analyze (real inference) → PENDING → confirm → alert →
notification → dashboard → alert lifecycle → journal → resolve → report →
download, plus 401/403/404/409/422 checks. Pest counts are never hardcoded: the
alert level expected is derived from the thresholds read from ``GET /settings``
and the count the model returned. The server log is checked for leaked secrets.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from tests.e2e.test_detection_http_real import IMAGE, _secrets, clean_database, prepared
from tests.e2e.test_http_smoke import run_server
from tests.support import load_test_env

pytestmark = [pytest.mark.real_http, pytest.mark.real_model]

__all__ = ["clean_database", "prepared"]  # fixtures re-used from the BE-07 HTTP tests


def _login(base: str, identifier: str, role: str) -> tuple[str, dict[str, str]]:
    password = load_test_env()[f"DEMO_{role}_PASSWORD"]
    response = httpx.post(
        f"{base}/api/v1/auth/login",
        json={"identifier": identifier, "password": password},
        timeout=10,
    )
    assert response.status_code == 200, response.text
    token: str = response.json()["accessToken"]
    return token, {"Authorization": f"Bearer {token}"}


def _level_for(count: int, thresholds: list[dict[str, Any]]) -> str:
    level = "NORMAL"
    for item in sorted(thresholds, key=lambda t: t["minCount"]):
        if count >= item["minCount"]:
            level = item["level"]
    return level


def _manual_boxes(n: int) -> list[dict[str, Any]]:
    return [
        {
            "x": 0.01 + (i % 10) * 0.09,
            "y": 0.9,
            "w": 0.02,
            "h": 0.02,
            "label": "ray_chong_canh",
            "source": "MANUAL",
        }
        for i in range(n)
    ]


def test_business_workflow_over_real_http(tmp_path: Path, prepared: None) -> None:
    tokens: list[str] = []
    with run_server(tmp_path, AI_ENABLED="true") as server:
        base = server.base_url
        assert (
            httpx.get(f"{base}/health/ready", timeout=10).json()["checks"]["ai"]["status"] == "up"
        )
        farmer_token, farmer = _login(base, "farmer", "FARMER")
        tech_token, tech = _login(base, "technician", "TECHNICIAN")
        tokens += [farmer_token, tech_token]

        with httpx.Client(base_url=base, timeout=120) as client:
            # ---------------------------------------------------- 401 / 403 / 404 / 422
            assert client.get("/api/v1/alerts").status_code == 401
            assert client.get("/api/v1/notifications").status_code == 401
            assert client.get("/api/v1/reports/1/download").status_code == 401
            settings = client.get("/api/v1/settings", headers=farmer).json()
            thresholds = settings["thresholds"]
            denied = client.put(
                "/api/v1/settings/thresholds", headers=tech, json={"thresholds": thresholds}
            )
            assert denied.status_code == 403
            assert client.get("/api/v1/alerts/987654", headers=farmer).status_code == 404
            assert client.get("/api/v1/journals/987654", headers=farmer).status_code == 404
            bad_period = client.post(
                "/api/v1/reports/preview",
                headers=farmer,
                json={"type": "OVERVIEW", "from": "2026-12-10", "to": "2026-12-01"},
            )
            assert bad_period.status_code == 422
            assert client.get("/api/v1/notifications", headers=farmer).json() == []

            # ---------------------------------------------------- real inference → alert
            stations = client.get("/api/v1/stations", headers=farmer).json()
            station = sorted(stations, key=lambda s: s["station"]["code"])[0]["station"]
            with IMAGE.open("rb") as handle:
                analyzed = client.post(
                    "/api/v1/detections/analyze",
                    headers=farmer,
                    data={"stationId": station["id"]},
                    files={"file": (IMAGE.name, handle, "image/jpeg")},
                )
            assert analyzed.status_code == 201, analyzed.text
            body = analyzed.json()
            detection = body["detection"]
            assert detection["verification"] == "PENDING"
            assert client.get("/api/v1/alerts", headers=farmer).json() == []  # PENDING: no alert

            watch_min = min(t["minCount"] for t in thresholds if t["level"] == "WATCH")
            model_count = int(detection["rawCount"])
            extra = max(0, watch_min - model_count)
            final_count = model_count + extra
            confirmed = client.post(
                f"/api/v1/detections/{detection['id']}/confirm",
                headers=farmer,
                json={
                    "imageId": body["image"]["id"],
                    "detectionId": detection["id"],
                    "boxes": [*detection["boxes"], *_manual_boxes(extra)],
                    "verification": "ADJUSTED" if extra else "VERIFIED",
                    "note": "Kiểm tra bằng mắt trên ảnh" if extra else "",
                },
            )
            assert confirmed.status_code == 200, confirmed.text
            saved = confirmed.json()
            expected_level = _level_for(final_count, thresholds)
            assert saved["record"]["trapCount"] == final_count
            alert = saved["alert"]
            assert alert is not None and alert["level"] == expected_level
            assert alert["pestCount"] == final_count and alert["status"] == "NEW"
            changed = client.post(
                f"/api/v1/detections/{detection['id']}/confirm",
                headers=farmer,
                json={
                    "imageId": body["image"]["id"],
                    "detectionId": detection["id"],
                    "boxes": detection["boxes"],
                    "verification": "REJECTED",
                    "note": "",
                },
            )
            assert changed.status_code == 409  # a confirmed detection is final

            # ---------------------------------------------------- notification + dashboard
            notes = client.get("/api/v1/notifications", headers=farmer).json()
            assert len(notes) == 1 and notes[0]["link"] == f"/alerts/{alert['id']}"
            assert client.get("/api/v1/notifications/unread-count", headers=tech).json() == {
                "unread": 1
            }
            summary = client.get("/api/v1/monitoring/summary", headers=farmer).json()
            assert summary["openAlerts"] == 1 and summary["latestTotalCount"] == final_count
            snapshot = client.get(f"/api/v1/stations/{station['id']}", headers=farmer).json()
            assert snapshot["latestRecord"]["detectionId"] == detection["id"]
            image_url = snapshot["latestImage"]["imageRef"]
            tokens.append(urlsplit(image_url).path.rsplit("/", 1)[1])
            assert httpx.get(f"{base}{urlsplit(image_url).path}", timeout=30).status_code == 200

            # ---------------------------------------------------- alert lifecycle
            alert_url = f"/api/v1/alerts/{alert['id']}"
            ack = client.post(f"{alert_url}/acknowledge", headers=tech)
            assert ack.status_code == 200 and ack.json()["status"] == "ACKNOWLEDGED"
            assert client.post(f"{alert_url}/acknowledge", headers=tech).status_code == 422
            assigned = client.post(
                f"{alert_url}/assign", headers=farmer, json={"userId": "usr_farmer"}
            )
            assert assigned.status_code == 403  # FARMER has no alert:assign
            assigned = client.post(
                f"{alert_url}/assign", headers=tech, json={"userId": "usr_farmer"}
            )
            assert assigned.status_code == 200
            progress = client.post(
                f"{alert_url}/status", headers=farmer, json={"status": "IN_PROGRESS"}
            )
            assert progress.status_code == 200
            with IMAGE.open("rb") as handle:
                attached = client.post(
                    f"{alert_url}/attachments",
                    headers=farmer,
                    files={"file": ("ảnh hiện trường.jpg", handle, "image/jpeg")},
                )
            assert attached.status_code == 200, attached.text
            attachment_url = attached.json()["attachments"][0]["url"]
            tokens.append(urlsplit(attachment_url).path.rsplit("/", 1)[1])
            fetched = httpx.get(f"{base}{urlsplit(attachment_url).path}", timeout=30)
            assert fetched.status_code == 200 and fetched.content == IMAGE.read_bytes()

            # ---------------------------------------------------- journal linked to the alert
            journal = client.post(
                "/api/v1/journals",
                headers=farmer,
                json={
                    "title": "Kiểm tra lộc non quanh trạm",
                    "type": "PEST_INSPECTION",
                    "farmId": station["farmId"],
                    "plotId": station["plotId"],
                    "stationId": station["id"],
                    "performedAt": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
                    "performedBy": "Nông dân demo",
                    "content": "Quan sát thực địa sau cảnh báo",
                    "alertId": alert["id"],
                    "outcome": "COMPLETED",
                    "resultNote": "",
                    "attachments": [],
                },
            )
            assert journal.status_code == 201, journal.text
            no_note = client.post(
                f"{alert_url}/status", headers=farmer, json={"status": "RESOLVED"}
            )
            assert no_note.status_code == 422
            assert no_note.json()["error"]["code"] == "RESOLUTION_NOTE_REQUIRED"
            resolved = client.post(
                f"{alert_url}/status",
                headers=farmer,
                json={"status": "RESOLVED", "note": "Đã kiểm tra thực địa và ghi nhật ký"},
            )
            assert resolved.status_code == 200 and resolved.json()["status"] == "RESOLVED"
            detail = client.get(alert_url, headers=farmer).json()
            assert [j["id"] for j in detail["journals"]] == [journal.json()["id"]]
            actions = [h["action"] for h in detail["alert"]["history"]]
            assert actions[0] == "CREATED" and "JOURNAL_LINKED" in actions
            assert actions[-1] == "STATUS_CHANGED"
            assert (
                client.get("/api/v1/monitoring/summary", headers=farmer).json()["openAlerts"] == 0
            )

            # ---------------------------------------------------- report → download
            today = datetime.now(UTC).date()
            params = {
                "type": "ALERTS",
                "from": (today - timedelta(days=1)).isoformat(),
                "to": today.isoformat(),
                "stationId": station["id"],
            }
            created = client.post("/api/v1/reports", headers=tech, json=params)
            assert created.status_code == 201, created.text
            report = created.json()
            rows = report["table"]["rows"]
            assert [r["code"] for r in rows] == [alert["code"]]
            download = client.get(report["report"]["file"]["downloadPath"], headers=farmer)
            assert download.status_code == 200
            assert download.headers["content-type"] == "text/csv; charset=utf-8"
            assert "filename*=UTF-8''" in download.headers["content-disposition"]
            assert download.headers["cache-control"] == "private, no-store"
            content = download.content.decode("utf-8-sig")
            table = list(csv.reader(io.StringIO(content)))
            assert ["Mã báo cáo", report["report"]["code"]] in table
            assert alert["code"] in content and "DEMO_DEFAULT" in content
            listed = client.get("/api/v1/reports", headers=farmer).json()
            assert [r["id"] for r in listed] == [report["report"]["id"]]

            activities = client.get("/api/v1/activities?limit=50", headers=farmer).json()
            kinds = {a["kind"] for a in activities}
            assert any(report["report"]["code"] in a["title"] for a in activities)
            assert {"DETECTION", "ALERT", "JOURNAL", "SYSTEM"} <= kinds  # reports log as SYSTEM
            assert client.post("/api/v1/auth/logout", headers=farmer).status_code == 204
            assert client.get("/api/v1/alerts", headers=farmer).status_code == 401

    log = server.log()
    for secret in [*_secrets(), *tokens]:
        assert secret not in log
    assert "postgresql://" not in log and "postgresql+asyncpg://" not in log
