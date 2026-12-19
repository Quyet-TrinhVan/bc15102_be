"""MOCKED_INTEGRATION: the FastAPI app in-process with fake database/storage.

These tests prove routing, middleware, error rendering and CORS. They do NOT
prove anything about PostgreSQL or MinIO (see the real_* suites).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError, OperationalError

from configs.database import DatabaseHealth
from configs.exceptions import NotFoundException, UnauthorizedException
from src.core.dependencies import get_database, get_storage
from src.infrastructure.storage.exceptions import (
    StorageBucketNotFoundError,
    StorageUnavailableError,
)
from src.infrastructure.storage.schemas import StorageHealth
from src.main import create_app
from tests.support import unit_settings

pytestmark = pytest.mark.mocked_integration

FE_ORIGIN = "https://agriguard-ai.agriguard.workers.dev"

# BE-07: production requires an https PUBLIC_BASE_URL (signed image URLs).
HTTPS_BASE = "https://api.example.test"


@dataclass
class FakeDatabase:
    health: DatabaseHealth = field(default_factory=lambda: DatabaseHealth("up", 1.0))

    async def check_health(self) -> DatabaseHealth:
        return self.health


@dataclass
class FakeStorage:
    health: StorageHealth = field(
        default_factory=lambda: StorageHealth("up", 1.0, {"agriguard-originals": True})
    )

    required_buckets: tuple[str, ...] = ("agriguard-originals",)

    async def check_health(self) -> StorageHealth:
        return self.health


class Payload(BaseModel):
    name: str
    count: int


def _add_probe_routes(app: FastAPI) -> None:
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    async def unauthorized() -> None:
        raise UnauthorizedException()

    async def not_found() -> None:
        raise NotFoundException(message="Không tìm thấy trang trại.")

    async def storage_down() -> None:
        raise StorageUnavailableError()

    async def bucket_missing() -> None:
        raise StorageBucketNotFoundError()

    async def db_unreachable() -> None:
        raise OperationalError("SELECT 1", {}, ConnectionRefusedError("refused"))

    async def db_integrity() -> None:
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    async def validate(payload: Payload) -> Payload:
        return payload

    app.add_api_route("/test/boom", boom)
    app.add_api_route("/test/unauthorized", unauthorized)
    app.add_api_route("/test/not-found", not_found)
    app.add_api_route("/test/storage-down", storage_down)
    app.add_api_route("/test/bucket-missing", bucket_missing)
    app.add_api_route("/test/db-unreachable", db_unreachable)
    app.add_api_route("/test/db-integrity", db_integrity)
    app.add_api_route("/test/validate", validate, methods=["POST"])


@pytest.fixture
def fakes() -> tuple[FakeDatabase, FakeStorage]:
    return FakeDatabase(), FakeStorage()


@pytest.fixture
def client(fakes: tuple[FakeDatabase, FakeStorage]) -> Iterator[TestClient]:
    app = create_app(unit_settings())
    _add_probe_routes(app)
    app.dependency_overrides[get_database] = lambda: fakes[0]
    app.dependency_overrides[get_storage] = lambda: fakes[1]
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_liveness(client: TestClient) -> None:
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert len(response.headers["X-Request-ID"]) == 32


def test_readiness_up(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "up"
    assert body["checks"]["storage"]["bucketsRequired"] == 1
    assert body["checks"]["storage"]["bucketsAvailable"] == 1
    assert "agriguard-originals" not in response.text  # no bucket names exposed
    assert body["checks"]["ai"] == {
        "status": "disabled",
        "latencyMs": None,
        "reason": "ai_disabled",
    }


@pytest.mark.parametrize("failing", ["database", "storage"])
def test_readiness_down_returns_503(
    client: TestClient, fakes: tuple[FakeDatabase, FakeStorage], failing: str
) -> None:
    if failing == "database":
        fakes[0].health = DatabaseHealth("down", 2.0, "unreachable")
    else:
        fakes[1].health = StorageHealth(
            "down", 2.0, {"agriguard-originals": False}, "bucket_missing"
        )
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"][failing]["status"] == "down"


def test_info_is_camel_case_and_has_no_internal_details(client: TestClient) -> None:
    response = client.get("/api/v1/info")
    assert response.status_code == 200
    body = response.json()
    assert body["apiVersion"] == "v1"
    assert body["serverTime"].endswith("+07:00")
    assert body["features"] == {"authentication": "disabled", "aiDetection": "disabled"}
    text = response.text
    for forbidden in ("127.0.0.1", "unit-test-db-password", "unit-test-minio-secret", "unit_user"):
        assert forbidden not in text


def test_request_id_is_propagated_or_replaced(client: TestClient) -> None:
    assert (
        client.get("/health/live", headers={"X-Request-ID": "fe-req-1"}).headers["X-Request-ID"]
        == "fe-req-1"
    )
    replaced = client.get("/health/live", headers={"X-Request-ID": "bad id <x>"})
    assert replaced.headers["X-Request-ID"] != "bad id <x>"


def test_404_error_envelope(client: TestClient) -> None:
    response = client.get("/does-not-exist", headers={"X-Request-ID": "rid-404"})
    assert response.status_code == 404
    body = response.json()
    assert body["success"] is False
    assert body["detail"] == body["error"]["message"]
    assert body["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert body["error"]["request_id"] == "rid-404" == body["meta"]["request_id"]
    assert response.headers["X-Request-ID"] == "rid-404"


def test_405_keeps_allow_header(client: TestClient) -> None:
    response = client.post("/health/live")
    assert response.status_code == 405
    assert response.headers["Allow"] == "GET"
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_422_validation_errors_map_for_frontend(client: TestClient) -> None:
    response = client.post("/test/validate", json={"name": "x", "count": "secret-input"})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert "count" in body["errors"]
    assert "secret-input" not in response.text


def test_malformed_json_is_422_validation_error(client: TestClient) -> None:
    response = client.post(
        "/test/validate", content=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_401_keeps_www_authenticate(client: TestClient) -> None:
    response = client.get("/test/unauthorized")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


def test_app_exception_custom_message(client: TestClient) -> None:
    response = client.get("/test/not-found")
    assert response.status_code == 404
    assert response.json()["detail"] == "Không tìm thấy trang trại."


def test_unhandled_error_is_safe_500(client: TestClient) -> None:
    response = client.get("/test/boom")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text
    assert "X-Request-ID" in response.headers


def test_storage_errors_have_their_own_status(client: TestClient) -> None:
    down = client.get("/test/storage-down")
    assert down.status_code == 503
    assert down.headers["Retry-After"] == "5"
    assert down.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
    missing = client.get("/test/bucket-missing")
    assert missing.status_code == 500
    assert missing.json()["error"]["code"] == "STORAGE_ERROR"


def test_database_errors_are_classified_not_blanket_mapped(client: TestClient) -> None:
    unreachable = client.get("/test/db-unreachable")
    assert unreachable.status_code == 503
    assert unreachable.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    integrity = client.get("/test/db-integrity")
    assert integrity.status_code == 500
    assert "duplicate key" not in integrity.text


def test_cors_allows_frontend_origin_and_exposes_request_id(client: TestClient) -> None:
    preflight = client.options(
        "/api/v1/info",
        headers={"Origin": FE_ORIGIN, "Access-Control-Request-Method": "GET"},
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == FE_ORIGIN
    simple = client.get("/api/v1/info", headers={"Origin": FE_ORIGIN})
    assert simple.headers["access-control-allow-origin"] == FE_ORIGIN
    exposed = {
        h.strip().lower() for h in simple.headers["access-control-expose-headers"].split(",")
    }
    assert {"x-request-id", "content-disposition"} <= exposed  # BE-10A FIX-02
    assert "*" not in exposed and preflight.headers["access-control-allow-origin"] != "*"


def test_cors_rejects_unknown_origin(client: TestClient) -> None:
    preflight = client.options(
        "/api/v1/info",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers
    simple = client.get("/api/v1/info", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in simple.headers


def test_openapi_and_docs(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert {"/health/live", "/health/ready", "/api/v1/info"} <= set(schema["paths"])
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200


def test_docs_disabled_in_production_by_default(fakes: tuple[FakeDatabase, FakeStorage]) -> None:
    app = create_app(unit_settings(APP_ENV="production", PUBLIC_BASE_URL=HTTPS_BASE))
    app.dependency_overrides[get_database] = lambda: fakes[0]
    app.dependency_overrides[get_storage] = lambda: fakes[1]
    with TestClient(app) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get("/health/live").status_code == 200


def test_docs_can_be_forced(fakes: tuple[FakeDatabase, FakeStorage]) -> None:
    for env, flag, expected in (("production", True, 200), ("development", False, 404)):
        base = HTTPS_BASE if env == "production" else "http://127.0.0.1:8000"
        app = create_app(unit_settings(APP_ENV=env, API_DOCS_ENABLED=flag, PUBLIC_BASE_URL=base))
        app.dependency_overrides[get_database] = lambda: fakes[0]
        app.dependency_overrides[get_storage] = lambda: fakes[1]
        with TestClient(app) as client:
            assert client.get("/openapi.json").status_code == expected
