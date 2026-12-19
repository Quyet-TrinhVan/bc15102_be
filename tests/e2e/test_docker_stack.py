"""DOCKER_INTEGRATION: containers of the isolated `agriguard-test` compose project.

Builds/starts the backend container, runs the one-shot bootstrap and restarts
the test PostgreSQL/MinIO containers to prove data persists in their volumes.
Never touches other compose projects and never removes volumes.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import text

from configs.database import Database
from configs.settings import PROJECT_ROOT, Settings
from scripts.import_sample_images import import_samples
from src.infrastructure.storage.minio_storage import MinioStorage
from tests.integration.detection_helpers import seed, truncate
from tests.support import (
    TEST_COMPOSE_PROJECT,
    load_test_env,
    real_settings,
    resolve_test_env_file,
    subprocess_env,
)

pytestmark = pytest.mark.docker_integration


def compose(
    *args: str, timeout: int = 600, overrides: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """`docker compose` on the test project only, with validated test values.

    The child environment does not inherit OS variables (compose would let them
    override ``--env-file``), so interpolation always uses the test values.
    """
    env = subprocess_env(overrides, docker=True)
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            TEST_COMPOSE_PROJECT,
            "--env-file",
            str(resolve_test_env_file()),
            *args,
        ],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"docker compose {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
    return result


def _backend_url() -> str:
    return f"http://127.0.0.1:{load_test_env()['BACKEND_HOST_PORT']}"


def _wait_ready(url: str, timeout: float = 60) -> httpx.Response:
    deadline = time.monotonic() + timeout
    last: httpx.Response | None = None
    while time.monotonic() < deadline:
        try:
            last = httpx.get(f"{url}/health/ready", timeout=5)
            if last.status_code == 200:
                return last
        except httpx.HTTPError:
            pass
        time.sleep(1)
    pytest.fail(f"backend not ready: {None if last is None else last.text}")


@pytest.fixture(scope="module", autouse=True)
def _fresh_image() -> None:
    """Build the backend image from the current sources once per module."""
    compose("build", "backend")
    compose("up", "-d", "--wait", "postgres", "minio")


@pytest.fixture(scope="module")
def settings() -> Settings:
    return real_settings()


def test_storage_bootstrap_one_shot_container() -> None:
    result = compose("--profile", "bootstrap", "run", "--rm", "storage-bootstrap")
    assert "Storage bootstrap completed" in result.stdout + result.stderr


def test_backend_container_ready_and_hardened() -> None:
    compose("run", "--rm", "backend", "alembic", "upgrade", "head")
    compose("up", "-d", "--force-recreate", "--wait", "backend")
    ready = _wait_ready(_backend_url())
    assert ready.json()["status"] == "ready"
    assert "agriguard-test-" not in ready.text  # no bucket names exposed
    assert ready.json()["checks"]["storage"]["bucketsAvailable"] == 3

    whoami = compose(
        "exec",
        "-T",
        "backend",
        "sh",
        "-c",
        "id -u; test ! -e /app/.env && echo NO_ENV; "
        "ls /app; ps -o args= 1 2>/dev/null || cat /proc/1/cmdline | tr '\\0' ' '",
    )
    lines = whoami.stdout.split()
    assert lines[0] == "10001"
    assert "NO_ENV" in lines
    # BE-07: /app/models exists only as the read-only model mount (compose volume);
    # the image itself contains no model, tests, datasets or scripts.
    assert "tests" not in lines and "datasets" not in lines and "scripts" not in lines
    assert "uvicorn" in whoami.stdout and "--workers 1" in whoami.stdout.replace("  ", " ")

    ps = json.loads(compose("ps", "--format", "json", "backend").stdout.splitlines()[0])
    publishers = ps["Publishers"]
    assert publishers and all(p["URL"] == "127.0.0.1" for p in publishers if p["PublishedPort"])

    current = compose("run", "--rm", "backend", "alembic", "current")
    assert "(head)" in current.stdout + current.stderr


def test_postgres_data_survives_restart(settings: Settings) -> None:
    schema = f"pytest_persist_{uuid.uuid4().hex[:8]}"

    async def write() -> None:
        db = Database(settings)
        try:
            async with db.engine.begin() as conn:
                await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
                await conn.execute(text(f'CREATE TABLE "{schema}".t (v text)'))
                await conn.execute(text(f'INSERT INTO "{schema}".t VALUES (:v)'), {"v": "kept"})
        finally:
            await db.dispose()

    async def read_and_drop() -> str:
        db = Database(settings)
        try:
            async with db.engine.begin() as conn:
                value = (await conn.execute(text(f'SELECT v FROM "{schema}".t'))).scalar_one()
                await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        finally:
            await db.dispose()
        return str(value)

    asyncio.run(write())
    compose("restart", "postgres")
    compose("up", "-d", "--wait", "postgres")
    assert asyncio.run(read_and_drop()) == "kept"


def test_minio_data_survives_restart(settings: Settings) -> None:
    key = f"pytest-persist/{uuid.uuid4().hex}.bin"
    bucket = settings.MINIO_BUCKET_ORIGINALS
    payload = b"persisted-object"

    async def put() -> None:
        storage = MinioStorage(settings)
        try:
            await storage.put_bytes(bucket, key, payload, content_type="application/octet-stream")
        finally:
            storage.close()

    async def get_and_delete() -> bytes:
        storage = MinioStorage(settings)
        try:
            data = await storage.get_bytes(bucket, key)
            await storage.delete_object(bucket, key)
        finally:
            storage.close()
        return data

    asyncio.run(put())
    compose("restart", "minio")
    compose("up", "-d", "--wait", "minio")
    assert asyncio.run(get_and_delete()) == payload
    # The backend reconnects on its own after the dependency restarts.
    _wait_ready(_backend_url())


def test_backend_container_runs_real_inference(settings: Settings) -> None:
    """BE-07: AI-enabled container with the read-only model mount, one real
    inference, signed original/annotated downloads, persistence across a restart
    and a graceful shutdown. Seed and sample import run from the host (the image
    ships no scripts or datasets)."""
    image_ls = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "ls", "agriguard-backend:local", "/app"],
        env=subprocess_env(docker=True),
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert "models" not in image_ls.stdout.split()  # never baked into the image

    asyncio.run(truncate(settings))
    asyncio.run(seed(settings))
    asyncio.run(_import_samples(settings))
    ai_on = {"AI_ENABLED": "true"}
    try:
        compose("run", "--rm", "backend", "alembic", "upgrade", "head")
        compose("up", "-d", "--force-recreate", "--wait", "backend", overrides=ai_on)
        url = _backend_url()
        ready = _wait_ready(url, timeout=180)
        assert ready.json()["checks"]["ai"]["status"] == "up"

        probe = compose(
            "exec",
            "-T",
            "backend",
            "sh",
            "-c",
            "python -c 'import cv2, ultralytics; print(\"IMPORT_OK\")'; "
            "touch /app/models/probe 2>/dev/null && echo WRITABLE || echo READ_ONLY",
            overrides=ai_on,
        )
        assert "IMPORT_OK" in probe.stdout and "READ_ONLY" in probe.stdout

        env = load_test_env()
        login = httpx.post(
            f"{url}/api/v1/auth/login",
            json={"identifier": "technician", "password": env["DEMO_TECHNICIAN_PASSWORD"]},
            timeout=10,
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['accessToken']}"}
        stations = httpx.get(f"{url}/api/v1/stations", headers=headers, timeout=10).json()
        station = sorted(stations, key=lambda s: s["station"]["code"])[0]["station"]["id"]
        image = PROJECT_ROOT / "datasets" / "test" / "images" / "V1 B01 20260906 05.jpg"
        with image.open("rb") as handle:
            analyzed = httpx.post(
                f"{url}/api/v1/detections/analyze",
                headers=headers,
                data={"stationId": station},
                files={"file": (image.name, handle, "image/jpeg")},
                timeout=120,
            )
        assert analyzed.status_code == 201, analyzed.text
        body = analyzed.json()
        detection = body["detection"]
        assert detection["inferenceDevice"] == "cpu"
        assert detection["rawCount"] == len(detection["boxes"])
        refs = (body["image"]["imageRef"], detection["annotatedImageRef"])
        # PUBLIC_BASE_URL of the test stack is the published backend port.
        assert all(ref.startswith(f"{url}/api/v1/images/") for ref in refs)
        original = httpx.get(refs[0], timeout=30)
        assert original.status_code == 200 and original.content == image.read_bytes()
        assert httpx.get(refs[1], timeout=30).headers["content-type"] == "image/jpeg"
        confirmed = httpx.post(
            f"{url}/api/v1/detections/{detection['id']}/confirm",
            headers=headers,
            json={
                "imageId": body["image"]["id"],
                "detectionId": detection["id"],
                "boxes": detection["boxes"],
                "verification": "VERIFIED",
                "note": "",
            },
            timeout=30,
        )
        assert confirmed.status_code == 200, confirmed.text

        # BE-08 business APIs inside the container (thresholds read from the API).
        thresholds = httpx.get(f"{url}/api/v1/settings", headers=headers, timeout=10).json()[
            "thresholds"
        ]
        count = detection["rawCount"]
        level = max((t for t in thresholds if count >= t["minCount"]), key=lambda t: t["minCount"])[
            "level"
        ]
        alert = confirmed.json()["alert"]
        assert (alert is None) == (level == "NORMAL")
        alerts = httpx.get(f"{url}/api/v1/alerts", headers=headers, timeout=10).json()
        assert len(alerts) == (0 if alert is None else 1)
        unread = httpx.get(f"{url}/api/v1/notifications/unread-count", headers=headers, timeout=10)
        assert unread.json() == {"unread": len(alerts)}
        summary = httpx.get(f"{url}/api/v1/monitoring/summary", headers=headers, timeout=10)
        assert summary.json()["latestTotalCount"] == count
        today = datetime.now(UTC).date().isoformat()
        report = httpx.post(
            f"{url}/api/v1/reports",
            headers=headers,
            json={"type": "PEST_MONITORING", "from": today, "to": today},
            timeout=30,
        )
        assert report.status_code == 201, report.text
        download_path = report.json()["report"]["file"]["downloadPath"]
        report_bytes = httpx.get(f"{url}{download_path}", headers=headers, timeout=30)
        assert report_bytes.status_code == 200
        assert report_bytes.headers["content-type"] == "text/csv; charset=utf-8"
        assert report_bytes.content.startswith(b"\xef\xbb\xbf")
        assert "Báo cáo" in report_bytes.content.decode("utf-8-sig")

        # Graceful shutdown: the engine is closed before the process exits.
        compose("stop", "backend", overrides=ai_on)
        logs = compose("logs", "--no-color", "backend", overrides=ai_on).stdout
        assert "Inference engine ready" in logs
        assert "Inference engine closed" in logs and "Shutdown complete" in logs
        for key in (
            "DB_PASSWORD",
            "MINIO_SECRET_KEY",
            "IMAGE_URL_SECRET",
            "DEMO_TECHNICIAN_PASSWORD",
        ):
            assert env[key] not in logs
        assert login.json()["accessToken"] not in logs

        # Persistence: after a restart the detection and both images are still there.
        compose("up", "-d", "--wait", "backend", overrides=ai_on)
        _wait_ready(url, timeout=180)
        login = httpx.post(
            f"{url}/api/v1/auth/login",
            json={"identifier": "technician", "password": env["DEMO_TECHNICIAN_PASSWORD"]},
            timeout=10,
        )
        headers = {"Authorization": f"Bearer {login.json()['accessToken']}"}
        detail = httpx.get(
            f"{url}/api/v1/detections/{detection['id']}", headers=headers, timeout=10
        ).json()
        assert detail["detection"]["verification"] == "VERIFIED"
        assert httpx.get(detail["image"]["imageRef"], timeout=30).content == image.read_bytes()
        assert httpx.get(detail["detection"]["annotatedImageRef"], timeout=30).status_code == 200
        persisted = httpx.get(f"{url}{download_path}", headers=headers, timeout=30)
        assert persisted.status_code == 200 and persisted.content == report_bytes.content
    finally:
        # Back to the default (AI disabled) container; data is cleaned, volumes kept.
        compose("up", "-d", "--force-recreate", "--wait", "backend")
        asyncio.run(truncate(settings))


async def _import_samples(settings: Settings) -> None:
    storage = MinioStorage(settings)
    try:
        report = await import_samples(storage, settings)
        assert report.catalog_size == 10 and not report.invalid
    finally:
        storage.close()
