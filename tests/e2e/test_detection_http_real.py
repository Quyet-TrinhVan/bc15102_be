"""REAL_HTTP + REAL_MODEL: BE-07 detection over a real uvicorn process.

Uses the agriguard-test stack (.env.test): the database is truncated, the demo
seed and the sample import run as real subprocesses, then a real server (with
``AI_ENABLED=true`` and the real checkpoint) is exercised over TCP with httpx:
multipart upload, sample analysis, signed image downloads, confirmation and
monitoring. The server log is checked for leaked secrets and tokens.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from configs.settings import PROJECT_ROOT
from tests.e2e.test_http_smoke import run_server
from tests.e2e.test_master_data_http_real import clean_database, run_seed
from tests.support import load_test_env, subprocess_env

pytestmark = [pytest.mark.real_http, pytest.mark.real_model]

__all__ = ["clean_database"]  # fixture re-used from the BE-06 HTTP tests
IMAGE = PROJECT_ROOT / "datasets" / "test" / "images" / "V1 B01 20260906 03.jpg"


def run_import(**overrides: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.import_sample_images"],
        cwd=PROJECT_ROOT,
        env=subprocess_env({"LOG_COLORIZE": "false", **overrides}),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.fixture
def prepared(clean_database: None) -> Iterator[None]:
    seeded = run_seed()
    assert seeded.returncode == 0, seeded.stderr
    imported = run_import()
    assert imported.returncode == 0, imported.stderr
    assert "catalog_size=10" in imported.stdout and "invalid=0" in imported.stdout
    refused = run_import(
        APP_ENV="production", DEMO_AUTH_ENABLED="false", PUBLIC_BASE_URL="https://api.example.test"
    )
    assert refused.returncode == 2
    assert "APP_ENV=production" in refused.stdout + refused.stderr
    yield


def _secrets() -> list[str]:
    env = load_test_env()
    keys = (
        "DB_PASSWORD",
        "MINIO_SECRET_KEY",
        "MINIO_ROOT_PASSWORD",
        "IMAGE_URL_SECRET",
        "DEMO_ADMIN_PASSWORD",
        "DEMO_FARMER_PASSWORD",
        "DEMO_TECHNICIAN_PASSWORD",
    )
    return [env[key] for key in keys if env.get(key)]


def test_detection_workflow_over_real_http(tmp_path: Path, prepared: None) -> None:
    env = load_test_env()
    with run_server(tmp_path, AI_ENABLED="true") as server:
        base = server.base_url
        ready = httpx.get(f"{base}/health/ready", timeout=10).json()
        assert ready["checks"]["ai"]["status"] == "up"

        login = httpx.post(
            f"{base}/api/v1/auth/login",
            json={"identifier": "farmer", "password": env["DEMO_FARMER_PASSWORD"]},
            timeout=10,
        )
        assert login.status_code == 200
        token = login.json()["accessToken"]
        headers = {"Authorization": f"Bearer {token}"}
        with httpx.Client(base_url=base, headers=headers, timeout=60) as client:
            stations = client.get("/api/v1/stations").json()
            station = sorted(stations, key=lambda s: s["station"]["code"])[0]["station"]["id"]
            samples = client.get("/api/v1/detections/samples").json()
            assert len(samples) == 10

            with IMAGE.open("rb") as handle:
                uploaded = client.post(
                    "/api/v1/detections/analyze",
                    data={"stationId": station},
                    files={"file": (IMAGE.name, handle, "image/jpeg")},
                )
            assert uploaded.status_code == 201, uploaded.text
            body = uploaded.json()
            detection = body["detection"]
            assert detection["verification"] == "PENDING"
            assert detection["rawCount"] == len(detection["boxes"])

            sample = client.post(
                "/api/v1/detections/analyze",
                data={"stationId": station, "sampleId": samples[0]["key"]},
            )
            assert sample.status_code == 201, sample.text

            # Signed URLs work without the session token (an <img> cannot send headers).
            image_tokens = []
            for url in (body["image"]["imageRef"], detection["annotatedImageRef"]):
                path = urlsplit(url).path
                image_tokens.append(path.rsplit("/", 1)[1])
                fetched = httpx.get(f"{base}{path}", timeout=30)
                assert fetched.status_code == 200
                assert fetched.headers["content-type"] == "image/jpeg"
            original = httpx.get(f"{base}{urlsplit(body['image']['imageRef']).path}", timeout=30)
            assert original.content == IMAGE.read_bytes()
            tampered = image_tokens[0][:-2] + ("AA" if image_tokens[0][-2:] != "AA" else "BB")
            assert httpx.get(f"{base}/api/v1/images/{tampered}", timeout=10).status_code == 403

            confirmed = client.post(
                f"/api/v1/detections/{detection['id']}/confirm",
                json={
                    "imageId": body["image"]["id"],
                    "detectionId": detection["id"],
                    "boxes": detection["boxes"],
                    "verification": "VERIFIED",
                    "note": "",
                },
            )
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["record"]["trapCount"] == detection["rawCount"]
            discarded = client.delete(f"/api/v1/detections/{sample.json()['detection']['id']}")
            assert discarded.status_code == 204

            summary = client.get("/api/v1/monitoring/summary").json()
            assert summary["latestTotalCount"] == detection["rawCount"]
            assert summary["stationsWithData"] == 1
            records = client.get("/api/v1/monitoring/records").json()
            assert [r["detectionId"] for r in records] == [detection["id"]]
            assert client.get("/api/v1/monitoring/trend").status_code == 200
            assert client.get("/api/v1/monitoring/stats").json()["pendingRecords"] == 0
            assert client.get("/api/v1/activities").status_code == 200

    log = server.log()
    assert "Inference engine ready" in log and "Inference engine closed" in log
    for secret in [*_secrets(), token, *image_tokens]:
        assert secret not in log
    assert "postgresql://" not in log and "postgresql+asyncpg://" not in log
    assert env["DB_USER"] + "@" not in log


def test_detection_is_refused_when_ai_is_disabled(tmp_path: Path, prepared: None) -> None:
    env = load_test_env()
    with run_server(tmp_path, AI_ENABLED="false") as server:
        ready = httpx.get(f"{server.base_url}/health/ready", timeout=10).json()
        assert ready["checks"]["ai"] == {
            "status": "disabled",
            "latencyMs": None,
            "reason": "ai_disabled",
        }
        login = httpx.post(
            f"{server.base_url}/api/v1/auth/login",
            json={"identifier": "admin", "password": env["DEMO_ADMIN_PASSWORD"]},
            timeout=10,
        )
        headers = {"Authorization": f"Bearer {login.json()['accessToken']}"}
        with IMAGE.open("rb") as handle:
            response = httpx.post(
                f"{server.base_url}/api/v1/detections/analyze",
                headers=headers,
                data={"stationId": "1"},
                files={"file": (IMAGE.name, handle, "image/jpeg")},
                timeout=30,
            )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "AI_DISABLED"
        # Monitoring still works without the model (read-only, persisted data).
        summary = httpx.get(
            f"{server.base_url}/api/v1/monitoring/summary", headers=headers, timeout=10
        )
        assert summary.status_code == 200
