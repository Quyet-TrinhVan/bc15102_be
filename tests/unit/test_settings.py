"""UNIT: settings validation (no environment files, no services)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from configs.settings import APPROVED_MODEL_SHA256, PROJECT_ROOT, Settings
from tests.support import UNIT_SETTINGS, unit_settings

pytestmark = pytest.mark.unit


def test_valid_settings_and_defaults() -> None:
    settings = unit_settings()
    assert settings.API_V1_PREFIX == "/api/v1"
    assert settings.TIMEZONE == "Asia/Ho_Chi_Minh"
    assert settings.AI_ENABLED is False
    assert settings.DEMO_AUTH_ENABLED is False
    assert settings.required_buckets() == (
        "agriguard-originals",
        "agriguard-detections",
        "agriguard-reports",
    )
    assert "https://agriguard-ai.agriguard.workers.dev" in settings.CORS_ALLOWED_ORIGINS
    assert settings.max_upload_size_bytes == 10 * 1024 * 1024


def test_secrets_are_hidden_in_repr_and_masked_url() -> None:
    settings = unit_settings()
    text = repr(settings) + str(settings.model_dump())
    assert "unit-test-db-password" not in text
    assert "unit-test-minio-secret" not in text
    masked = settings.database_url_masked()
    assert "unit-test-db-password" not in masked
    assert masked == "postgresql+asyncpg://unit_user:***@127.0.0.1:1/unit_db"


def test_database_url_escapes_special_characters() -> None:
    settings = unit_settings(DB_PASSWORD="p@ss:w/rd#1")
    url = settings.database_url()
    assert url.password == "p@ss:w/rd#1"
    assert url.drivername == "postgresql+asyncpg"


@pytest.mark.parametrize(
    "missing", ["DB_HOST", "DB_PASSWORD", "MINIO_ENDPOINT", "MINIO_SECRET_KEY"]
)
def test_required_fields(missing: str) -> None:
    values = {k: v for k, v in UNIT_SETTINGS.items() if k != missing}
    with pytest.raises(ValidationError) as info:
        Settings(_env_file=None, **values)
    assert missing in str(info.value)


def test_validation_errors_do_not_echo_input() -> None:
    with pytest.raises(ValidationError) as info:
        unit_settings(DB_PORT="not-a-port-secret-value")
    assert "not-a-port-secret-value" not in str(info.value)


def test_cors_csv_parsing_and_normalization() -> None:
    settings = unit_settings(
        CORS_ALLOWED_ORIGINS="http://localhost:5173/, https://example.org ,http://localhost:5173"
    )
    assert settings.CORS_ALLOWED_ORIGINS == ["http://localhost:5173", "https://example.org"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("CORS_ALLOWED_ORIGINS", "*"),
        ("CORS_ALLOWED_ORIGINS", "localhost:5173"),
        ("CORS_ALLOWED_ORIGINS", "http://localhost:5173/path"),
        ("CORS_ALLOWED_HEADERS", "*"),
        ("CORS_ALLOWED_METHODS", "GET,FOO"),
        ("MINIO_ENDPOINT", "http://minio:9000"),
        ("MINIO_ENDPOINT", "minio:99999"),
        ("MINIO_PUBLIC_ENDPOINT", "https://cdn.example.org/path"),
        ("MINIO_BUCKET_REPORTS", "Bad_Bucket"),
        ("MINIO_BUCKET_REPORTS", "192.168.1.1"),
        ("API_V1_PREFIX", "api/v1/"),
        ("TIMEZONE", "Mars/Olympus"),
        ("APP_ENV", "staging"),
        ("AI_MODEL_SHA256", "abc"),
        ("MINIO_PRESIGNED_URL_TTL_SECONDS", 10),
        ("DB_POOL_SIZE", 0),
    ],
)
def test_invalid_values_are_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        unit_settings(**{field: value})


def test_bucket_names_must_be_distinct() -> None:
    with pytest.raises(ValidationError, match="distinct"):
        unit_settings(MINIO_BUCKET_REPORTS="agriguard-originals")


def test_choices_are_case_insensitive() -> None:
    settings = unit_settings(APP_ENV="TEST", LOG_LEVEL="debug")
    assert settings.APP_ENV == "test"
    assert settings.LOG_LEVEL == "DEBUG"


def test_sha256_is_normalized() -> None:
    digest = "EB51AE3AC40B2B6F7D600A84F4396303B13A3572F573A6B7174FEF674BD2F59C"
    assert digest.lower() == unit_settings(AI_MODEL_SHA256=digest).AI_MODEL_SHA256
    assert unit_settings(AI_MODEL_SHA256="").AI_MODEL_SHA256 == APPROVED_MODEL_SHA256
    assert unit_settings().AI_MODEL_SHA256 == APPROVED_MODEL_SHA256


@pytest.mark.parametrize("env", ["demo", "production"])
def test_demo_and_production_require_strong_secrets(env: str) -> None:
    with pytest.raises(ValidationError, match="12\\+ characters"):
        unit_settings(APP_ENV=env, DB_PASSWORD="change_me_password")
    with pytest.raises(ValidationError, match="12\\+ characters"):
        unit_settings(APP_ENV=env, MINIO_SECRET_KEY="short")
    with pytest.raises(ValidationError, match="DEBUG"):
        unit_settings(APP_ENV=env, DEBUG=True)
    https = "https://api.example.test"
    assert env == unit_settings(APP_ENV=env, PUBLIC_BASE_URL=https).APP_ENV


def test_unimplemented_features_cannot_be_enabled() -> None:
    # Demo authentication is implemented since BE-06 (see test_auth_units.py);
    # enabling it without configured accounts is still refused.
    with pytest.raises(ValidationError, match="DEMO_ADMIN_PASSWORD is required"):
        unit_settings(DEMO_AUTH_ENABLED=True)
    # BE-07: AI_ENABLED is wired into the lifespan (real engine), so it is accepted now.
    assert unit_settings(AI_ENABLED=True).AI_ENABLED is True


def test_ai_engine_settings() -> None:
    settings = unit_settings()
    assert settings.ai_model_path() == PROJECT_ROOT / "models/yolo/v3/best.pt"
    assert unit_settings(AI_MODEL_PATH="/srv/m.pt").ai_model_path() == Path("/srv/m.pt")
    assert (settings.AI_MAX_CONCURRENCY, settings.AI_MAX_PENDING_REQUESTS) == (1, 4)
    with pytest.raises(ValidationError, match="AI_MAX_CONCURRENCY"):
        unit_settings(AI_MAX_CONCURRENCY=2)


def test_env_example_is_valid_and_has_only_placeholders() -> None:
    example = PROJECT_ROOT / ".env.example"
    settings = Settings(_env_file=example)
    assert settings.APP_ENV == "development"
    text = example.read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith(
            (
                "DB_PASSWORD=",
                "MINIO_SECRET_KEY=",
                "MINIO_ROOT_PASSWORD=",
                "DEMO_ADMIN_PASSWORD=",
                "DEMO_FARMER_PASSWORD=",
                "DEMO_TECHNICIAN_PASSWORD=",
                "IMAGE_URL_SECRET=",
            )
        ):
            assert line.split("=", 1)[1].startswith("change_me")
    # Demo authentication is off by default; the placeholders are refused if enabled.
    assert settings.DEMO_AUTH_ENABLED is False
    assert "DEMO_ADMIN_PASSWORD=change_me" in text


def test_importing_the_app_module_has_no_side_effects() -> None:
    """Without any configuration, importing src.main must succeed (lazy app)."""
    code = (
        "import src.main, configs.database, src.infrastructure.storage.minio_storage;"
        "assert src.main._default_app.cache_info().currsize == 0"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
