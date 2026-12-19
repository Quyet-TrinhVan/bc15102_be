"""MOCKED_INTEGRATION: detection, monitoring and image-proxy endpoints in-process (BE-07).

No PostgreSQL, MinIO or model is used: every request here is decided before any
query (authentication, form validation, AI disabled, token signature). Real
behaviour is covered by ``test_detection_api_real.py`` and the HTTP e2e tests.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncGenerator, Iterator, MutableMapping
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from src.core.streaming import ClosingStreamingResponse
from src.main import create_app
from src.modules.images.tokens import ImageScope, ImageTokenSigner
from src.utils.clock import utc_now
from tests.support import UNIT_IMAGE_URL_SECRET, unit_settings

pytestmark = pytest.mark.mocked_integration

PROTECTED = [
    ("GET", "/api/v1/detections/samples"),
    ("POST", "/api/v1/detections/analyze"),
    ("GET", "/api/v1/detections"),
    ("GET", "/api/v1/detections/1"),
    ("POST", "/api/v1/detections/1/confirm"),
    ("DELETE", "/api/v1/detections/1"),
    ("GET", "/api/v1/stations/1/images"),
    ("GET", "/api/v1/monitoring/summary"),
    ("GET", "/api/v1/monitoring/trend"),
    ("GET", "/api/v1/monitoring/records"),
    ("GET", "/api/v1/monitoring/stats"),
    ("GET", "/api/v1/monitoring/plots"),
    ("GET", "/api/v1/activities"),
]
JPEG_HEADER = b"\xff\xd8\xff\xe0" + b"\x00" * 64


@pytest.fixture
def passwords() -> dict[str, str]:
    return {role: f"Pw-{secrets.token_urlsafe(16)}" for role in ("ADMIN", "FARMER", "TECHNICIAN")}


@pytest.fixture
def client(passwords: dict[str, str]) -> Iterator[TestClient]:
    settings = unit_settings(
        DEMO_AUTH_ENABLED=True,
        DEMO_ADMIN_PASSWORD=passwords["ADMIN"],
        DEMO_FARMER_PASSWORD=passwords["FARMER"],
        DEMO_TECHNICIAN_PASSWORD=passwords["TECHNICIAN"],
        MAX_UPLOAD_SIZE_MB=1,
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def headers(client: TestClient, passwords: dict[str, str]) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"identifier": "farmer", "password": passwords["FARMER"]}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['accessToken']}"}


def code(response_json: dict[str, object]) -> object:
    error = response_json["error"]
    assert isinstance(error, dict)
    return error["code"]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_new_endpoints_require_login(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path)
    assert response.status_code == 401
    assert code(response.json()) == "AUTHENTICATION_REQUIRED"


def test_analyze_is_refused_with_503_when_ai_is_disabled(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.post(
        "/api/v1/detections/analyze",
        headers=headers,
        data={"stationId": "1"},
        files={"file": ("trap.jpg", JPEG_HEADER, "image/jpeg")},
    )
    assert response.status_code == 503
    assert code(response.json()) == "AI_DISABLED"
    sample = client.post(
        "/api/v1/detections/analyze",
        headers=headers,
        data={"stationId": "1", "sampleId": "smp-0123456789abcdef"},
    )
    assert sample.status_code == 503
    assert code(sample.json()) == "AI_DISABLED"


def test_analyze_form_validation(client: TestClient, headers: dict[str, str]) -> None:
    url = "/api/v1/detections/analyze"
    # No Content-Length (chunked body) -> 411 before anything is parsed.
    chunked = client.post(url, headers=headers, content=iter([b"x" * 10]))
    assert chunked.status_code == 411
    assert code(chunked.json()) == "UPLOAD_SIZE_REQUIRED"
    # Declared size above the limit -> 413 without reading the body.
    too_big = client.post(
        url,
        headers=headers,
        data={"stationId": "1"},
        files={"file": ("big.jpg", b"\xff" * (1024 * 1024 + 70 * 1024), "image/jpeg")},
    )
    assert too_big.status_code == 413
    assert code(too_big.json()) == "IMAGE_TOO_LARGE"
    # JSON/base64 bodies are not accepted.
    as_json = client.post(url, headers=headers, json={"stationId": "1", "image": "data:..."})
    assert as_json.status_code == 422
    assert code(as_json.json()) == "INVALID_IMAGE_SOURCE"
    # Unknown field, missing station, both sources, neither source, bad time.
    cases = [
        ({"stationId": "1", "extra": "x"}, True, "VALIDATION_ERROR", "extra"),
        ({}, True, "VALIDATION_ERROR", "stationId"),
        ({"stationId": "abc"}, True, "VALIDATION_ERROR", "stationId"),
        ({"stationId": "1", "sampleId": "smp-1"}, True, "INVALID_IMAGE_SOURCE", "file"),
        ({"stationId": "1"}, False, "INVALID_IMAGE_SOURCE", "file"),
        (
            {"stationId": "1", "capturedAt": "2026-12-01T08:00:00"},
            True,
            "INVALID_CAPTURE_TIME",
            "capturedAt",
        ),
        ({"stationId": "1", "source": "SAMPLE"}, True, "INVALID_IMAGE_SOURCE", "source"),
    ]
    for data, with_file, error_code, field in cases:
        files = {"file": ("trap.jpg", JPEG_HEADER, "image/jpeg")} if with_file else None
        response = client.post(url, headers=headers, data=data, files=files)
        assert response.status_code == 422, (data, response.text)
        body = response.json()
        assert code(body) == error_code, data
        assert field in body["errors"], data
    # A text value in the file field is refused.
    text_file = client.post(url, headers=headers, data={"stationId": "1", "file": "abc"})
    assert text_file.status_code == 422


def test_invalid_path_ids_are_404(client: TestClient, headers: dict[str, str]) -> None:
    assert client.get("/api/v1/detections/abc", headers=headers).status_code == 404
    assert client.delete("/api/v1/detections/0", headers=headers).status_code == 404
    response = client.get("/api/v1/stations/x/images", headers=headers)
    assert response.status_code == 404
    assert code(response.json()) == "STATION_NOT_FOUND"


def test_monitoring_query_validation(client: TestClient, headers: dict[str, str]) -> None:
    bad = client.get("/api/v1/monitoring/trend?granularity=hour", headers=headers)
    assert bad.status_code == 422
    reversed_range = client.get(
        "/api/v1/monitoring/records?from=2026-12-10&to=2026-12-01", headers=headers
    )
    assert reversed_range.status_code == 422


def test_image_proxy_rejects_forged_and_expired_tokens(client: TestClient) -> None:
    for token in ("garbage", "v1.abc.def", "v1." + "a" * 700):
        response = client.get(f"/api/v1/images/{token}")
        assert response.status_code == 403, token
        assert code(response.json()) == "IMAGE_TOKEN_INVALID", token
    # Over-long tokens are refused by path validation before any work.
    assert client.get("/api/v1/images/v1." + "a" * 900).status_code == 422
    key = "trap-images/2026/12/01/1/abc.jpg"
    forged, _ = ImageTokenSigner(b"x" * 48, 900).sign(ImageScope.ORIGINALS, key, now=utc_now())
    response = client.get(f"/api/v1/images/{forged}")
    assert response.status_code == 403
    assert code(response.json()) == "IMAGE_TOKEN_INVALID"
    signer = ImageTokenSigner(UNIT_IMAGE_URL_SECRET.encode(), 900)
    expired, _ = signer.sign(ImageScope.ORIGINALS, key, now=utc_now() - timedelta(hours=1))
    response = client.get(f"/api/v1/images/{expired}")
    assert response.status_code == 403
    assert code(response.json()) == "IMAGE_TOKEN_EXPIRED"
    # Responses never echo the token.
    assert expired not in response.text


def test_openapi_documents_multipart_analyze_and_new_paths(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    analyze = paths["/api/v1/detections/analyze"]["post"]
    multipart = analyze["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert multipart["properties"]["file"]["format"] == "binary"
    assert {"200", "201", "411", "413", "415", "503"} <= set(analyze["responses"])
    for path in (
        "/api/v1/detections/samples",
        "/api/v1/detections/{detection_id}/confirm",
        "/api/v1/stations/{station_id}/images",
        "/api/v1/monitoring/summary",
        "/api/v1/activities",
        "/api/v1/images/{token}",
    ):
        assert path in paths, path


async def test_image_stream_is_closed_when_the_client_goes_away() -> None:
    """AC-20: the storage generator is closed on completion and on a failed send."""
    state = {"closed": 0, "sent_chunks": 0}

    async def chunks() -> AsyncGenerator[bytes, None]:
        try:
            for _ in range(5):
                yield b"x" * 10
        finally:
            state["closed"] += 1

    async def receive() -> MutableMapping[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def broken_send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            state["sent_chunks"] += 1
            raise OSError("client disconnected")

    scope: dict[str, Any] = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "GET"}
    response = ClosingStreamingResponse(chunks(), media_type="image/jpeg", headers={})
    with pytest.raises(ClientDisconnect):  # Starlette maps the OSError of send
        await response(scope, receive, broken_send)
    assert state == {"closed": 1, "sent_chunks": 1}

    async def ok_send(message: MutableMapping[str, Any]) -> None:
        return None

    response = ClosingStreamingResponse(chunks(), media_type="image/jpeg", headers={})
    await response(scope, receive, ok_send)
    assert state["closed"] == 2
