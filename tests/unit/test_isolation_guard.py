"""Unit: the guard that keeps real-service tests on the isolated test stack (AUD-057)
and the bucket-policy check used by the non-destructive bootstrap (AUD-054)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from configs.settings import Settings
from src.infrastructure.storage.bootstrap import bucket_policy_is_private
from tests import support
from tests.support import UNIT_SETTINGS, check_test_isolation, read_env_file

pytestmark = pytest.mark.unit


def _valid_test_config() -> dict[str, str]:
    values = dict.fromkeys(Settings.model_fields, "placeholder")
    values.update(
        {
            "APP_ENV": "test",
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "25432",
            "DB_NAME": "agriguard_test",
            "DB_USER": "agriguard_test_user",
            "DB_PASSWORD": "unit-pass-a",
            "MINIO_ENDPOINT": "127.0.0.1:29000",
            "MINIO_PUBLIC_ENDPOINT": "localhost:29000",
            "MINIO_ACCESS_KEY": "agriguard-test-app",
            "MINIO_SECRET_KEY": "unit-secret-a",
            "MINIO_BUCKET_ORIGINALS": "agriguard-test-originals",
            "MINIO_BUCKET_DETECTIONS": "agriguard-test-detections",
            "MINIO_BUCKET_REPORTS": "agriguard-test-reports",
            "MINIO_ROOT_USER": "agriguard-test-root",
            "MINIO_ROOT_PASSWORD": "unit-root-a",
            "POSTGRES_HOST_PORT": "25432",
            "MINIO_API_HOST_PORT": "29000",
            "MINIO_CONSOLE_HOST_PORT": "29001",
            "BACKEND_HOST_PORT": "18000",
            "IMAGE_URL_SECRET": "unit-image-secret-test",
        }
    )
    return values


def _dev_config() -> dict[str, str]:
    values = dict.fromkeys(Settings.model_fields, "placeholder")
    values.update(
        {
            "APP_ENV": "development",
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "5442",
            "DB_NAME": "agriguard",
            "DB_USER": "agriguard_app",
            "DB_PASSWORD": "unit-pass-dev",
            "MINIO_ENDPOINT": "127.0.0.1:9010",
            "MINIO_PUBLIC_ENDPOINT": "localhost:9010",
            "MINIO_ACCESS_KEY": "agriguard-app",
            "MINIO_SECRET_KEY": "unit-secret-dev",
            "MINIO_BUCKET_ORIGINALS": "agriguard-originals",
            "MINIO_BUCKET_DETECTIONS": "agriguard-detections",
            "MINIO_BUCKET_REPORTS": "agriguard-reports",
            "MINIO_ROOT_USER": "agriguard-root",
            "MINIO_ROOT_PASSWORD": "unit-root-dev",
            "POSTGRES_HOST_PORT": "5442",
            "MINIO_API_HOST_PORT": "9010",
            "MINIO_CONSOLE_HOST_PORT": "9011",
            "BACKEND_HOST_PORT": "8000",
            "IMAGE_URL_SECRET": "unit-image-secret-dev",
        }
    )
    return values


def test_valid_isolated_config_passes() -> None:
    assert check_test_isolation(_valid_test_config(), _dev_config()) == []


def test_development_config_is_rejected() -> None:
    problems = check_test_isolation(_dev_config())
    text = "; ".join(problems)
    assert "APP_ENV must be 'test'" in text
    for key in ("DB_NAME", "DB_USER", "MINIO_ACCESS_KEY", "MINIO_BUCKET_ORIGINALS"):
        assert f"{key} must be a dedicated test name" in text


def test_reusing_development_values_is_rejected() -> None:
    dev = _dev_config()
    reused = {**_valid_test_config(), "DB_PASSWORD": dev["DB_PASSWORD"], "DB_PORT": "5442"}
    reused["POSTGRES_HOST_PORT"] = "5442"
    text = "; ".join(check_test_isolation(reused, dev))
    assert "DB_PASSWORD must differ from the development .env" in text
    assert "DB_PORT must differ from the development .env" in text


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("DB_HOST", "db.example.internal", "DB_HOST must be localhost"),
        ("MINIO_ENDPOINT", "minio.example.internal:29000", "MINIO_ENDPOINT must point"),
        ("DB_PORT", "5432", "DB_PORT must equal"),
        ("MINIO_ENDPOINT", "127.0.0.1:9000", "MINIO_ENDPOINT port must equal"),
    ],
)
def test_non_test_endpoints_are_rejected(key: str, value: str, message: str) -> None:
    config = {**_valid_test_config(), key: value}
    assert any(message in problem for problem in check_test_isolation(config))


def test_missing_keys_are_reported_instead_of_falling_back() -> None:
    config = _valid_test_config()
    del config["DB_PASSWORD"]
    del config["MINIO_ROOT_PASSWORD"]
    problems = check_test_isolation(config)
    assert problems == ["missing keys (no fallback allowed): DB_PASSWORD, MINIO_ROOT_PASSWORD"]


def test_load_test_env_fails_on_unsafe_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unsafe = tmp_path / "unsafe.env"
    unsafe.write_text(
        "\n".join(f"{k}={v}" for k, v in _dev_config().items()) + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("AGRIGUARD_TEST_ENV_FILE", str(unsafe))
    with pytest.raises(pytest.fail.Exception, match="Unsafe test configuration"):
        support.load_test_env()

    monkeypatch.setenv("AGRIGUARD_TEST_ENV_FILE", str(tmp_path / "absent.env"))
    with pytest.raises(pytest.fail.Exception, match="is missing"):
        support.load_test_env()


def test_read_env_file_parses_quotes_and_comments(tmp_path: Path) -> None:
    path = tmp_path / "x.env"
    path.write_text('# c\nA=1\nB="two words"\n\nC=\n', encoding="utf-8")
    assert read_env_file(path) == {"A": "1", "B": "two words", "C": ""}


def test_real_settings_ignore_os_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = {key: str(value) for key, value in UNIT_SETTINGS.items()}
    monkeypatch.setattr(support, "load_test_env", lambda: fake)
    monkeypatch.setenv("DB_HOST", "dev-db.example.internal")
    monkeypatch.setenv("DB_NAME", "agriguard")
    monkeypatch.setenv("APP_ENV", "development")
    settings = support.real_settings()
    assert (settings.DB_HOST, settings.DB_NAME, settings.APP_ENV) == (
        "127.0.0.1",
        "unit_db",
        "test",
    )


def _policy(*statements: dict[str, object]) -> str:
    return json.dumps({"Version": "2012-10-17", "Statement": list(statements)})


@pytest.mark.parametrize(
    ("policy", "private"),
    [
        (_policy(), True),
        (_policy({"Effect": "Deny", "Principal": "*", "Action": "s3:*"}), True),
        (_policy({"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject"}), False),
        (
            _policy(
                {"Effect": "Deny", "Action": "s3:DeleteBucket"},
                {"Effect": "Allow", "Action": "s3:ListBucket"},
            ),
            False,
        ),
        (json.dumps({"Statement": {"Effect": "Allow", "Action": "s3:*"}}), False),
        (json.dumps({"Statement": "Allow"}), False),
        (json.dumps({"Statement": ["Allow"]}), False),
        (json.dumps(["Allow"]), False),
        ("not json", False),
    ],
)
def test_bucket_policy_is_private(policy: str, private: bool) -> None:
    assert bucket_policy_is_private(policy) is private
