"""Isolated stack for the frontend real-browser tests (BE-10A FIX-07).

Runs backend commands against the ``agriguard-test`` stack ONLY: every value comes
from the validated test file (``.env.test`` or ``AGRIGUARD_TEST_ENV_FILE``) through
``tests.support`` — no OS environment, no development ``.env``. Prints no values.

Usage (from ``bc15102_be``, test containers up:
``docker compose -p agriguard-test --env-file .env.test up -d --wait postgres minio``)::

    uv run python -m tests.browser_stack reset         # TRUNCATE the test database
    uv run python -m tests.browser_stack migrate       # alembic upgrade head (test DB)
    uv run python -m tests.browser_stack seed          # scripts.seed_demo (test DB)
    uv run python -m tests.browser_stack samples       # scripts.import_sample_images (test MinIO)
    uv run python -m tests.browser_stack serve [port]  # uvicorn, AI enabled, default port 18100
    uv run python -m tests.browser_stack serve [port] --historical-demo
        # same, with DEMO_HISTORICAL_OBSERVATIONS_ENABLED=true (BE-10A.1 browser tests)

``reset`` is destructive by design and refuses anything but the test database.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys

from tests.support import real_settings, subprocess_env

DEFAULT_PORT = "18100"


def _reset() -> int:
    from tests.integration.detection_helpers import truncate

    settings = real_settings()  # guarded: APP_ENV=test, test host/port/database names
    if settings.APP_ENV != "test" or "test" not in settings.DB_NAME:
        print("refusing: not the isolated test database", file=sys.stderr)
        return 2
    asyncio.run(truncate(settings))
    print("test database truncated")
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {"reset", "migrate", "seed", "samples", "serve"}:
        print(__doc__, file=sys.stderr)
        return 2
    command = argv[0]
    if command == "reset":
        return _reset()
    options = [arg for arg in argv[1:] if arg.startswith("--")]
    if set(options) - {"--historical-demo"}:
        print(__doc__, file=sys.stderr)
        return 2
    positional = [arg for arg in argv[1:] if not arg.startswith("--")]
    port = positional[0] if positional else DEFAULT_PORT
    env = subprocess_env(
        {
            "LOG_COLORIZE": "false",
            "AI_ENABLED": "true",
            "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}",
            "DEMO_HISTORICAL_OBSERVATIONS_ENABLED": str(
                "--historical-demo" in options and command == "serve"
            ).lower(),
        }
    )
    python = sys.executable
    commands = {
        "migrate": [python, "-m", "alembic", "upgrade", "head"],
        "seed": [python, "-m", "scripts.seed_demo"],
        "samples": [python, "-m", "scripts.import_sample_images"],
        "serve": [
            python,
            "-m",
            "uvicorn",
            "src.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            port,
            "--workers",
            "1",
        ],
    }
    return subprocess.call(commands[command], env=env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
