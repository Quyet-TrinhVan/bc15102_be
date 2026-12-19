"""UNIT: request id, error body, database error classification."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import DBAPIError, OperationalError

from configs.database import classify_database_error
from configs.exceptions import ERROR_MESSAGES, ErrorCode, ErrorDetail, error_code_for_status
from configs.responses import build_error_body
from src.core.middleware.request_id import resolve_request_id

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("value", ["abc-123", "a.b:c_d", "x" * 128])
def test_valid_client_request_id_is_kept(value: str) -> None:
    assert resolve_request_id(value) == value


@pytest.mark.parametrize("value", [None, "", "x" * 129, "bad id", "<script>", "a\nb", "é"])
def test_invalid_client_request_id_is_replaced(value: str | None) -> None:
    generated = resolve_request_id(value)
    assert generated != value
    assert len(generated) == 32


def test_error_body_shape_is_frontend_compatible() -> None:
    details = [
        ErrorDetail(field="farmId", location="body", code="MISSING", message="Bắt buộc"),
        ErrorDetail(field="farmId", location="body", code="OTHER", message="Khác"),
    ]
    body = build_error_body(ErrorCode.VALIDATION_ERROR, "Sai", request_id="rid", details=details)
    assert body["success"] is False
    assert body["detail"] == "Sai"
    assert body["errors"] == {"farmId": "Bắt buộc"}
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["request_id"] == "rid"
    assert body["meta"]["request_id"] == "rid"
    assert "errors" not in build_error_body(ErrorCode.CONFLICT, "x", request_id="r")


def test_every_error_code_has_a_message_and_statuses_map() -> None:
    assert set(ERROR_MESSAGES) == set(ErrorCode)
    assert error_code_for_status(404) is ErrorCode.RESOURCE_NOT_FOUND
    assert error_code_for_status(418) is ErrorCode.HTTP_ERROR
    assert error_code_for_status(502) is ErrorCode.INTERNAL_SERVER_ERROR


class _FakeAsyncpgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__("fake")
        self.sqlstate = sqlstate


def _dbapi(orig: BaseException) -> DBAPIError:
    return OperationalError("SELECT 1", {}, orig)


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (TimeoutError(), "timeout"),
        (ConnectionRefusedError(), "unreachable"),
        (_dbapi(_FakeAsyncpgError("28P01")), "authentication_failed"),
        (_dbapi(_FakeAsyncpgError("28000")), "authentication_failed"),
        (_dbapi(_FakeAsyncpgError("3D000")), "database_not_found"),
        (_dbapi(OSError("refused")), "unreachable"),
        (_dbapi(_FakeAsyncpgError("23505")), "database_error"),
        (ValueError(), "unexpected_error"),
    ],
)
def test_classify_database_error(exc: BaseException, reason: str) -> None:
    assert classify_database_error(exc) == reason
