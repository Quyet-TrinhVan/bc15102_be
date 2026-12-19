"""MOCKED_INTEGRATION: demo authentication endpoints in-process (BE-06).

No PostgreSQL or MinIO is used: auth state lives in memory and the protected
business routes are rejected (401/403) before any query. Business behaviour
against PostgreSQL is covered by ``test_master_data_api_real.py``.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src.main import create_app
from tests.support import unit_settings

pytestmark = pytest.mark.mocked_integration

PROTECTED_READS = [
    "/api/v1/users",
    "/api/v1/users/usr_admin",
    "/api/v1/roles",
    "/api/v1/regions",
    "/api/v1/farms",
    "/api/v1/farms/1",
    "/api/v1/plots",
    "/api/v1/plots/1",
    "/api/v1/stations",
    "/api/v1/stations/1",
    "/api/v1/stations/1/configuration",
    "/api/v1/stations/1/trap-sessions",
    "/api/v1/auth/me",
]
FARM_WRITES = [
    ("POST", "/api/v1/farms"),
    ("PUT", "/api/v1/farms/1"),
    ("PATCH", "/api/v1/farms/1/image"),
    ("POST", "/api/v1/plots"),
    ("PUT", "/api/v1/plots/1"),
]
FARM_DELETES = [("DELETE", "/api/v1/farms/1"), ("DELETE", "/api/v1/plots/1")]
STATION_WRITES = [
    ("POST", "/api/v1/stations"),
    ("PUT", "/api/v1/stations/1"),
    ("DELETE", "/api/v1/stations/1"),
    ("PUT", "/api/v1/stations/1/configuration"),
    ("POST", "/api/v1/stations/1/trap-sessions"),
    ("POST", "/api/v1/trap-sessions/1/close"),
]


@pytest.fixture
def passwords() -> dict[str, str]:
    return {role: f"Pw-{secrets.token_urlsafe(16)}" for role in ("ADMIN", "FARMER", "TECHNICIAN")}


@pytest.fixture
def client(passwords: dict[str, str]) -> Iterator[TestClient]:
    settings = unit_settings(
        DEMO_AUTH_ENABLED=True,
        DEMO_AUTH_LOGIN_MAX_FAILURES=3,
        DEMO_ADMIN_PASSWORD=passwords["ADMIN"],
        DEMO_FARMER_PASSWORD=passwords["FARMER"],
        DEMO_TECHNICIAN_PASSWORD=passwords["TECHNICIAN"],
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as test_client:
        yield test_client


def login(client: TestClient, identifier: str, password: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"identifier": identifier, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def test_login_me_logout_flow(client: TestClient, passwords: dict[str, str]) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"identifier": "Technician", "password": passwords["TECHNICIAN"], "remember": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"accessToken", "expiresAt", "remember", "user", "role"}
    assert body["user"]["roleCode"] == "TECHNICIAN"
    assert body["user"]["lastLoginAt"] is not None
    assert body["role"]["permissions"] and "users:manage" not in body["role"]["permissions"]
    assert body["remember"] is True
    headers = {"Authorization": f"Bearer {body['accessToken']}"}

    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["id"] == "usr_technician"
    assert me.json()["accessToken"] == body["accessToken"]

    logout = client.post("/api/v1/auth/logout", headers=headers)
    assert logout.status_code == 204 and logout.content == b""
    after = client.get("/api/v1/auth/me", headers=headers)
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "SESSION_INVALID"
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 401


def test_failed_login_is_generic_and_secret_free(
    client: TestClient, passwords: dict[str, str]
) -> None:
    for identifier, password in (("admin", passwords["FARMER"]), ("ghost", passwords["ADMIN"])):
        response = client.post(
            "/api/v1/auth/login", json={"identifier": identifier, "password": password}
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"
        assert response.json()["detail"] == "Tên đăng nhập hoặc mật khẩu không đúng."
        assert password not in response.text


def test_login_validation_errors(client: TestClient) -> None:
    response = client.post("/api/v1/auth/login", json={"identifier": "admin"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_login_is_throttled_after_repeated_failures(
    client: TestClient, passwords: dict[str, str]
) -> None:
    for _ in range(3):
        client.post("/api/v1/auth/login", json={"identifier": "admin", "password": "wrong-pw"})
    response = client.post(
        "/api/v1/auth/login", json={"identifier": "admin", "password": passwords["ADMIN"]}
    )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "TOO_MANY_LOGIN_ATTEMPTS"
    assert int(response.headers["Retry-After"]) >= 1


@pytest.mark.parametrize("path", PROTECTED_READS)
def test_protected_routes_need_a_session(client: TestClient, path: str) -> None:
    missing = client.get(path)
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert missing.headers["WWW-Authenticate"] == "Bearer"
    invalid = client.get(path, headers={"Authorization": "Bearer not-a-session"})
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "SESSION_INVALID"
    basic = client.get(path, headers={"Authorization": "Basic YWRtaW46eA=="})
    assert basic.status_code == 401


@pytest.mark.parametrize(("method", "path"), FARM_WRITES + FARM_DELETES + STATION_WRITES)
def test_writes_need_a_session(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path, json={}).status_code == 401


@pytest.mark.parametrize(("method", "path"), FARM_WRITES + FARM_DELETES)
@pytest.mark.parametrize("role", ["FARMER", "TECHNICIAN"])
def test_only_admin_manages_farms_and_plots(
    client: TestClient, passwords: dict[str, str], role: str, method: str, path: str
) -> None:
    headers = login(client, role.lower(), passwords[role])
    response = client.request(method, path, json={}, headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize(("method", "path"), STATION_WRITES)
def test_farmer_cannot_manage_stations_or_trap_sessions(
    client: TestClient, passwords: dict[str, str], method: str, path: str
) -> None:
    headers = login(client, "farmer", passwords["FARMER"])
    response = client.request(method, path, json={}, headers=headers)
    assert response.status_code == 403


def test_read_only_users_and_roles(client: TestClient, passwords: dict[str, str]) -> None:
    headers = login(client, "farmer", passwords["FARMER"])
    users = client.get("/api/v1/users", headers=headers)
    assert users.status_code == 200
    assert [u["roleCode"] for u in users.json()] == ["ADMIN", "FARMER", "TECHNICIAN"]
    for password in passwords.values():
        assert password not in users.text
    assert client.get("/api/v1/users/usr_nobody", headers=headers).status_code == 404
    roles = client.get("/api/v1/roles", headers=headers).json()
    assert {r["code"] for r in roles} == {"ADMIN", "FARMER", "TECHNICIAN"}
    assert client.post("/api/v1/users", json={}, headers=headers).status_code == 405


def test_auth_disabled_returns_503() -> None:
    with TestClient(create_app(unit_settings(DEMO_AUTH_ENABLED=False))) as client:
        login_response = client.post(
            "/api/v1/auth/login", json={"identifier": "admin", "password": "whatever-123"}
        )
        assert login_response.status_code == 503
        assert login_response.json()["error"]["code"] == "AUTH_DISABLED"
        farms = client.get("/api/v1/farms", headers={"Authorization": "Bearer x"})
        assert farms.status_code == 503


def test_openapi_documents_bearer_security(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    bearer = schema["components"]["securitySchemes"]["DemoBearer"]
    assert (bearer["type"], bearer["scheme"]) == ("http", "bearer")
    paths = schema["paths"]
    for path in (
        "/api/v1/auth/login",
        "/api/v1/auth/me",
        "/api/v1/auth/logout",
        "/api/v1/regions",
        "/api/v1/farms/{farm_id}/image",
        "/api/v1/stations/{station_id}/configuration",
        "/api/v1/stations/{station_id}/trap-sessions",
        "/api/v1/trap-sessions/{session_id}/close",
    ):
        assert path in paths, path
    assert "security" not in paths["/api/v1/auth/login"]["post"]
    assert paths["/api/v1/farms"]["get"]["security"] == [{"DemoBearer": []}]
    assert "refreshToken" not in str(schema)


def test_role_and_actor_sent_by_the_client_are_ignored(
    client: TestClient, passwords: dict[str, str]
) -> None:
    headers = {
        **login(client, "farmer", passwords["FARMER"]),
        "X-User-Role": "ADMIN",
        "X-User-Id": "usr_admin",
    }
    spoofed = {
        "code": "FARM-X",
        "name": "Vườn",
        "areaHa": 1,
        "lat": 20,
        "lng": 105,
        "role": "ADMIN",
        "roleCode": "ADMIN",
        "permissions": ["farm:write"],
    }
    response = client.post("/api/v1/farms", json=spoofed, headers=headers)
    assert response.status_code == 403
    me = client.get("/api/v1/auth/me", headers=headers).json()
    assert me["user"]["id"] == "usr_farmer" and me["role"]["code"] == "FARMER"
