"""REAL_HTTP: BE-06 demo authentication and master data over a real uvicorn process.

Uses the agriguard-test stack (.env.test): the database is truncated, the demo
seed command runs as a real subprocess, then a real server is exercised over
TCP with httpx (not TestClient). Demo passwords come from .env.test and are
checked to be absent from the server log.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from configs.database import Database
from configs.settings import PROJECT_ROOT
from src.db.models import metadata
from tests.e2e.test_http_smoke import FE_ORIGIN, run_server
from tests.support import load_test_env, real_settings, subprocess_env

pytestmark = pytest.mark.real_http

ROLES = ("ADMIN", "FARMER", "TECHNICIAN")


async def _truncate() -> None:
    database = Database(real_settings(), application_name="agriguard-pytest-http")
    try:
        names = ", ".join(table.name for table in metadata.sorted_tables)
        async with database.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    finally:
        await database.dispose()


def run_seed(**overrides: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.seed_demo"],
        cwd=PROJECT_ROOT,
        env=subprocess_env({"LOG_COLORIZE": "false", **overrides}),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture
def clean_database() -> Iterator[None]:
    asyncio.run(_truncate())
    yield
    asyncio.run(_truncate())


def login(http: httpx.Client, role: str) -> dict[str, str]:
    password = load_test_env()[f"DEMO_{role}_PASSWORD"]
    response = http.post(
        "/api/v1/auth/login", json={"identifier": role.lower(), "password": password}
    )
    assert response.status_code == 200, response.json().get("error")
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def test_seed_command_is_explicit_idempotent_and_refuses_production(
    clean_database: None,
) -> None:
    first = run_seed()
    assert first.returncode == 0, first.stderr
    assert "farms                    0        1      1" in first.stdout
    second = run_seed()
    assert second.returncode == 0
    assert "farms                    1        0      1" in second.stdout
    refused = run_seed(
        APP_ENV="production", DEMO_AUTH_ENABLED="false", PUBLIC_BASE_URL="https://api.example.test"
    )
    assert refused.returncode == 2
    assert "Refused" in refused.stderr
    env = load_test_env()
    output = first.stdout + first.stderr + refused.stdout + refused.stderr
    for key in ("DB_PASSWORD", *(f"DEMO_{role}_PASSWORD" for role in ROLES)):
        assert env[key] not in output


def test_demo_auth_and_master_data_over_http(clean_database: None, tmp_path: Path) -> None:
    assert run_seed().returncode == 0
    tokens: list[str] = []
    with (
        run_server(tmp_path) as server,
        httpx.Client(base_url=server.base_url, timeout=15) as http,
    ):
        # Unauthenticated access is refused.
        assert http.get("/api/v1/farms").status_code == 401
        bad = http.post(
            "/api/v1/auth/login", json={"identifier": "admin", "password": "wrong-password"}
        )
        assert bad.status_code == 401
        assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"

        sessions = {role: login(http, role) for role in ROLES}
        tokens.extend(h["Authorization"].removeprefix("Bearer ") for h in sessions.values())
        for role, headers in sessions.items():
            me = http.get("/api/v1/auth/me", headers=headers)
            assert me.status_code == 200 and me.json()["user"]["roleCode"] == role

        # Every role reads master data.
        farmer = sessions["FARMER"]
        farms = http.get("/api/v1/farms", headers=farmer).json()
        assert [f["farm"]["code"] for f in farms] == ["FARM-CP-001"]
        farm_id = farms[0]["farm"]["id"]
        plots = http.get("/api/v1/plots", params={"farmId": farm_id}, headers=farmer).json()
        plot_b = next(p["id"] for p in plots if p["code"] == "PLOT-B")
        stations = http.get("/api/v1/stations", headers=farmer).json()
        assert {s["station"]["deviceStatus"] for s in stations} == {"OFFLINE"}
        assert http.get("/api/v1/regions", headers=farmer).status_code == 200
        assert len(http.get("/api/v1/users", headers=farmer).json()) == 3

        # Permissions follow the role matrix.
        new_farm = {
            "code": "FARM-HTTP",
            "name": "Vườn HTTP",
            "areaHa": 1.2,
            "lat": 20.7,
            "lng": 105.3,
        }
        for role in ("FARMER", "TECHNICIAN"):
            denied = http.post("/api/v1/farms", json=new_farm, headers=sessions[role])
            assert denied.status_code == 403
        created_farm = http.post("/api/v1/farms", json=new_farm, headers=sessions["ADMIN"])
        assert created_farm.status_code == 201
        station = {
            "code": "CP-HTTP",
            "name": "Trạm HTTP",
            "farmId": farm_id,
            "plotId": plot_b,
            "deviceStatus": "OFFLINE",
            "lat": 20.7046,
            "lng": 105.3296,
        }
        assert http.post("/api/v1/stations", json=station, headers=farmer).status_code == 403
        technician = sessions["TECHNICIAN"]
        created = http.post("/api/v1/stations", json=station, headers=technician)
        assert created.status_code == 201, created.text
        station_id = created.json()["id"]

        config = http.put(
            f"/api/v1/stations/{station_id}/configuration",
            json={
                "captureTimes": ["07:00", "17:30"],
                "captureFrequency": "TWICE_DAILY",
                "flashEnabled": True,
            },
            headers=technician,
        )
        assert config.status_code == 200
        assert config.json()["captureTimes"] == ["07:00", "17:30"]

        trap_url = f"/api/v1/stations/{station_id}/trap-sessions"
        assert http.post(trap_url, headers=farmer).status_code == 403
        started = http.post(trap_url, json={"trapType": "Bẫy vàng"}, headers=technician)
        assert started.status_code == 201, started.text
        listed = http.get(trap_url, headers=farmer).json()
        assert [s["session"]["status"] for s in listed].count("ACTIVE") == 1
        closed = http.post(
            f"/api/v1/trap-sessions/{started.json()['id']}/close", headers=technician
        )
        assert closed.status_code == 200 and closed.json()["status"] == "CLOSED"

        assert http.delete(f"/api/v1/stations/{station_id}", headers=technician).status_code == 204
        farm_url = f"/api/v1/farms/{created_farm.json()['id']}"
        assert http.delete(farm_url, headers=sessions["ADMIN"]).status_code == 204

        # CORS preflight from the frontend origin allows the Authorization header.
        preflight = http.options(
            "/api/v1/farms",
            headers={
                "Origin": FE_ORIGIN,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == FE_ORIGIN

        # Swagger UI is available with the bearer scheme (development/test only).
        assert http.get("/docs").status_code == 200
        schema = http.get("/openapi.json").json()
        assert "DemoBearer" in schema["components"]["securitySchemes"]

        # Logout ends the session.
        out = http.post("/api/v1/auth/logout", headers=farmer)
        assert out.status_code == 204
        assert http.get("/api/v1/auth/me", headers=farmer).status_code == 401

    log = server.log()
    env = load_test_env()
    for key in ("DB_PASSWORD", "MINIO_SECRET_KEY", *(f"DEMO_{role}_PASSWORD" for role in ROLES)):
        assert env[key] not in log
    for token in tokens:
        assert token not in log
    assert "Authorization" not in log
    assert "Traceback" not in log
    assert "Demo login succeeded" in log


def test_sessions_end_when_the_server_restarts(clean_database: None, tmp_path: Path) -> None:
    with run_server(tmp_path) as server, httpx.Client(base_url=server.base_url) as http:
        headers = login(http, "ADMIN")
        assert http.get("/api/v1/auth/me", headers=headers).status_code == 200
    with run_server(tmp_path) as server, httpx.Client(base_url=server.base_url) as http:
        assert http.get("/api/v1/auth/me", headers=headers).status_code == 401
