"""REAL_HTTP_SMOKE: a real uvicorn process on a free TCP port (not TestClient).

Uses the agriguard-test stack (.env.test). Also checks real failure modes by
starting the server against an unreachable database / missing bucket.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from configs.settings import PROJECT_ROOT
from tests.support import free_port, load_test_env, subprocess_env

pytestmark = pytest.mark.real_http

FE_ORIGIN = "https://agriguard-ai.agriguard.workers.dev"


@dataclass
class Server:
    base_url: str
    process: subprocess.Popen[str]
    log_path: Path

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8")


@contextmanager
def run_server(tmp_path: Path, **overrides: str) -> Iterator[Server]:
    port = free_port()
    env = subprocess_env({"LOG_COLORIZE": "false", **overrides})
    log_path = tmp_path / f"uvicorn-{port}.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "src.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--workers",
                "1",
                "--no-access-log",
            ],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        server = Server(f"http://127.0.0.1:{port}", process, log_path)
        try:
            deadline = time.monotonic() + 30
            while True:
                if process.poll() is not None:
                    pytest.fail(f"uvicorn exited early:\n{server.log()}")
                try:
                    if httpx.get(f"{server.base_url}/health/live", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline:
                    pytest.fail(f"uvicorn did not start:\n{server.log()}")
                time.sleep(0.2)
            yield server
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def test_real_server_end_to_end(tmp_path: Path) -> None:
    with run_server(tmp_path) as server:
        with httpx.Client(base_url=server.base_url, timeout=10) as http:
            live = http.get("/health/live")
            assert live.status_code == 200 and live.json() == {"status": "alive"}

            ready = http.get("/health/ready")
            assert ready.status_code == 200, ready.text
            assert ready.json()["checks"]["database"]["status"] == "up"
            assert ready.json()["checks"]["storage"]["status"] == "up"
            assert "agriguard-test" not in ready.text  # bucket names are not exposed

            info = http.get(
                "/api/v1/info", headers={"Origin": FE_ORIGIN, "X-Request-ID": "smoke-1"}
            )
            assert info.status_code == 200
            assert info.json()["environment"] == "test"
            assert info.headers["X-Request-ID"] == "smoke-1"
            assert info.headers["access-control-allow-origin"] == FE_ORIGIN

            not_allowed = http.post("/health/live")
            assert not_allowed.status_code == 405
            assert not_allowed.headers["Allow"] == "GET"
            assert not_allowed.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
            assert not_allowed.headers["X-Request-ID"]

            missing = http.get("/api/v1/does-not-exist")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

            assert http.get("/openapi.json").status_code == 200
            assert http.get("/docs").status_code == 200
            assert http.get("/redoc").status_code == 200
        server.process.send_signal(signal.SIGTERM)
        # Uvicorn shuts down gracefully, then re-raises SIGTERM (exit status -15).
        assert server.process.wait(timeout=15) in (0, -signal.SIGTERM)

    log = server.log()
    assert log.count("Application startup complete") == 1
    assert log.count("GET /api/v1/info -> 200") == 1  # one access line, no duplicate
    assert "Shutdown complete" in log
    assert "Database engine disposed" in log
    assert "Finished server process" in log
    assert "smoke-1" in log
    env = load_test_env()
    for secret_key in ("DB_PASSWORD", "MINIO_SECRET_KEY", "MINIO_ROOT_PASSWORD"):
        assert env[secret_key] not in log
    assert "Traceback" not in log


def test_ready_is_503_when_database_is_unreachable(tmp_path: Path) -> None:
    with run_server(tmp_path, DB_PORT=str(free_port()), DB_HOST="127.0.0.1") as server:
        response = httpx.get(f"{server.base_url}/health/ready", timeout=15)
        assert httpx.get(f"{server.base_url}/health/live", timeout=5).status_code == 200
    assert response.status_code == 503
    body = response.json()
    assert body["checks"]["database"] == {
        "status": "down",
        "latencyMs": body["checks"]["database"]["latencyMs"],
        "reason": "unreachable",
    }
    assert body["checks"]["storage"]["status"] == "up"


def test_ready_is_503_when_minio_is_unreachable(tmp_path: Path) -> None:
    with run_server(tmp_path, MINIO_ENDPOINT=f"127.0.0.1:{free_port()}") as server:
        response = httpx.get(f"{server.base_url}/health/ready", timeout=15)
    assert response.status_code == 503
    assert response.json()["checks"]["storage"]["reason"] == "unreachable"
    assert response.json()["checks"]["database"]["status"] == "up"


def test_invalid_configuration_fails_fast(tmp_path: Path) -> None:
    env = subprocess_env({"CORS_ALLOWED_ORIGINS": "*"})
    result = subprocess.run(
        [sys.executable, "-m", "uvicorn", "src.main:app", "--port", str(free_port())],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "CORS_ALLOWED_ORIGINS" in output
    assert load_test_env()["DB_PASSWORD"] not in output


def test_ready_is_503_when_minio_credentials_are_rejected(tmp_path: Path) -> None:
    with run_server(tmp_path, MINIO_SECRET_KEY="definitely-not-the-secret") as server:
        response = httpx.get(f"{server.base_url}/health/ready", timeout=15)
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    storage = response.json()["checks"]["storage"]
    assert (storage["status"], storage["reason"]) == ("down", "permission_denied")


def test_ready_is_503_when_database_credentials_are_rejected(tmp_path: Path) -> None:
    with run_server(tmp_path, DB_PASSWORD="definitely-not-the-password") as server:
        response = httpx.get(f"{server.base_url}/health/ready", timeout=15)
    assert response.status_code == 503
    database = response.json()["checks"]["database"]
    assert (database["status"], database["reason"]) == ("down", "authentication_failed")


def test_production_mode_hides_docs(tmp_path: Path) -> None:
    # Production never runs demo authentication (BE-06): it must be off explicitly.
    with (
        run_server(
            tmp_path,
            APP_ENV="production",
            DEMO_AUTH_ENABLED="false",
            PUBLIC_BASE_URL="https://api.example.test",
        ) as server,
        httpx.Client(base_url=server.base_url, timeout=10) as http,
    ):
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert http.get(path).status_code == 404
        assert http.get("/health/ready").status_code == 200


def test_production_refuses_demo_authentication(tmp_path: Path) -> None:
    env = subprocess_env(
        {
            "APP_ENV": "production",
            "DEMO_AUTH_ENABLED": "true",
            "PUBLIC_BASE_URL": "https://api.example.test",
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "uvicorn", "src.main:app", "--port", str(free_port())],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "Demo Authentication must not be enabled when APP_ENV=production" in output
    values = load_test_env()
    for key in ("DB_PASSWORD", "DEMO_ADMIN_PASSWORD", "DEMO_FARMER_PASSWORD"):
        assert values[key] not in output
