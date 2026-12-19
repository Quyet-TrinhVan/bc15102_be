"""Helpers shared by the test suites (no fixtures; see conftest.py)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from configs.settings import PROJECT_ROOT, Settings

ENV_TEST_FILE = PROJECT_ROOT / ".env.test"
TEST_COMPOSE_PROJECT = "agriguard-test"

# Complete, valid configuration that never touches a real service.
UNIT_SETTINGS: dict[str, Any] = {
    "APP_ENV": "test",
    "DB_HOST": "127.0.0.1",
    "DB_PORT": 1,
    "DB_NAME": "unit_db",
    "DB_USER": "unit_user",
    "DB_PASSWORD": "unit-test-db-password",
    "MINIO_ENDPOINT": "127.0.0.1:1",
    "MINIO_ACCESS_KEY": "unit-app",
    "MINIO_SECRET_KEY": "unit-test-minio-secret",
    "MINIO_PUBLIC_ENDPOINT": "localhost:9999",
    "LOG_COLORIZE": False,
}
# Unit-test-only image URL secret (32+ characters, not a real credential).
UNIT_IMAGE_URL_SECRET = "unit-test-image-url-secret-0123456789abcdef"
UNIT_SETTINGS["IMAGE_URL_SECRET"] = UNIT_IMAGE_URL_SECRET


def unit_settings(**overrides: Any) -> Settings:
    """Settings built only from arguments (no .env, no OS secrets needed)."""
    values = {**UNIT_SETTINGS, **overrides}
    return Settings(_env_file=None, **values)


def read_env_file(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser for env files (used to start subprocesses)."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})
_COMPOSE_KEYS = (
    "POSTGRES_HOST_PORT",
    "MINIO_API_HOST_PORT",
    "MINIO_CONSOLE_HOST_PORT",
    "BACKEND_HOST_PORT",
)
_ROOT_KEYS = ("MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD")
_MUST_DIFFER_FROM_DEV = (
    "DB_PORT",
    "DB_NAME",
    "DB_PASSWORD",
    "MINIO_ENDPOINT",
    "MINIO_ACCESS_KEY",
    "MINIO_SECRET_KEY",
    "MINIO_ROOT_PASSWORD",
    "MINIO_BUCKET_ORIGINALS",
    "MINIO_BUCKET_DETECTIONS",
    "MINIO_BUCKET_REPORTS",
    "IMAGE_URL_SECRET",
    *_COMPOSE_KEYS,
)


def check_test_isolation(
    values: Mapping[str, str], dev_values: Mapping[str, str] | None = None
) -> list[str]:
    """Return every reason why ``values`` is not a safe, isolated test config."""
    problems: list[str] = []
    required = {*Settings.model_fields, *_ROOT_KEYS, *_COMPOSE_KEYS}
    missing = sorted(key for key in required if key not in values)
    if missing:
        # Missing keys would fall back to OS variables or the development .env.
        problems.append("missing keys (no fallback allowed): " + ", ".join(missing))
    get = values.get
    if get("APP_ENV") != "test":
        problems.append("APP_ENV must be 'test'")
    if get("DB_HOST") not in _LOCAL_HOSTS:
        problems.append("DB_HOST must be localhost/127.0.0.1 (isolated test stack)")
    for key in ("MINIO_ENDPOINT", "MINIO_PUBLIC_ENDPOINT"):
        if (get(key) or "").partition(":")[0] not in _LOCAL_HOSTS:
            problems.append(f"{key} must point to localhost/127.0.0.1")
    if get("DB_PORT") != get("POSTGRES_HOST_PORT"):
        problems.append("DB_PORT must equal the test compose POSTGRES_HOST_PORT")
    if (get("MINIO_ENDPOINT") or "").partition(":")[2] != get("MINIO_API_HOST_PORT"):
        problems.append("MINIO_ENDPOINT port must equal the test compose MINIO_API_HOST_PORT")
    for key in (
        "DB_NAME",
        "DB_USER",
        "MINIO_ACCESS_KEY",
        "MINIO_ROOT_USER",
        "MINIO_BUCKET_ORIGINALS",
        "MINIO_BUCKET_DETECTIONS",
        "MINIO_BUCKET_REPORTS",
    ):
        if "test" not in (get(key) or ""):
            problems.append(f"{key} must be a dedicated test name (contain 'test')")
    if dev_values:
        for key in _MUST_DIFFER_FROM_DEV:
            if key in dev_values and get(key) == dev_values[key]:
                problems.append(f"{key} must differ from the development .env")
    return problems


def resolve_test_env_file() -> Path:
    """Explicit test env file: $AGRIGUARD_TEST_ENV_FILE or <project>/.env.test."""
    override = os.environ.get("AGRIGUARD_TEST_ENV_FILE")
    return Path(override) if override else ENV_TEST_FILE


def load_test_env() -> dict[str, str]:
    """Validated test configuration. Fails (never skips) when unsafe or missing."""
    path = resolve_test_env_file()
    if not path.is_file():
        pytest.fail(
            f"{path.name} is missing: real-service tests need the isolated test stack "
            "(see README, section Tests)."
        )
    values = read_env_file(path)
    dev_file = PROJECT_ROOT / ".env"
    dev_values = read_env_file(dev_file) if dev_file.is_file() and dev_file != path else None
    problems = check_test_isolation(values, dev_values)
    if problems:
        pytest.fail("Unsafe test configuration: " + "; ".join(problems))
    return values


def real_settings() -> Settings:
    """Settings of the isolated test stack, built ONLY from the validated test file.

    Explicit init values take precedence over OS environment variables and the
    development ``.env``, so an exported variable can never redirect a test.
    Derive variants with ``model_copy(update=...)`` using already-typed values
    (e.g. ``SecretStr``): ``model_copy`` does not validate.
    """
    values = load_test_env()
    fields: dict[str, Any] = {k: v for k, v in values.items() if k in Settings.model_fields}
    return Settings(_env_file=None, **fields)


def subprocess_env(
    overrides: Mapping[str, str] | None = None, *, docker: bool = False
) -> dict[str, str]:
    """Environment for child processes: PATH + validated test values only.

    OS variables (which could point to development services) are not inherited,
    except what the Docker CLI needs to find its daemon when ``docker=True``.
    Docker Compose gives OS variables precedence over ``--env-file`` values, so
    this is what keeps compose interpolation on the test values.
    """
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    if docker:
        env.update({k: v for k, v in os.environ.items() if k == "HOME" or k.startswith("DOCKER_")})
    return {**env, **load_test_env(), **(overrides or {})}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@contextlib.asynccontextmanager
async def silent_tcp_server() -> AsyncIterator[int]:
    """A TCP server that accepts connections and never answers (forces timeouts)."""
    writers: list[asyncio.StreamWriter] = []

    async def handle(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writers.append(writer)

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port: int = server.sockets[0].getsockname()[1]
    try:
        yield port
    finally:
        for writer in writers:
            writer.close()
        server.close()
        await server.wait_closed()
