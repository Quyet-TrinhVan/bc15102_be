"""Explicit, idempotent and non-destructive MinIO bootstrap for AgriGuard.

Run once per environment (never from the application)::

    uv run python -m src.infrastructure.storage.bootstrap

Uses the MinIO root credentials (``MINIO_ROOT_USER`` / ``MINIO_ROOT_PASSWORD``)
only for this one-shot job:

1. Pre-flight (read-only): every required bucket that already exists must be
   private, i.e. have no bucket policy, or a policy without any ``Allow``
   statement. If one is not, the job stops **before changing anything** and
   asks for explicit administrative remediation. It never deletes or rewrites
   a bucket policy, never deletes objects or buckets.
2. Creates missing buckets (private: no bucket policy). Safe to run concurrently.
3. Creates/updates only the policy it manages (``agriguard-app-readwrite``),
   limited to the AgriGuard buckets.
4. Creates the application user (``MINIO_ACCESS_KEY``) if it does not exist. An
   existing user keeps its secret (no silent password change); the managed
   policy is attached if missing.
5. Verifies that the application credentials can access every bucket.

Exit codes: 0 success, 1 storage/network error, 2 refused (configuration or
unsafe existing state). Secrets are never printed.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import urllib3
from loguru import logger
from minio import Minio
from minio.credentials.providers import StaticProvider
from minio.error import MinioAdminException, S3Error
from minio.minioadmin import MinioAdmin
from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from configs.logging_settings import setup_logging
from configs.settings import ENV_FILE, Settings, get_settings
from src.infrastructure.storage.exceptions import StorageError, StoragePermissionError
from src.infrastructure.storage.minio_storage import MinioStorage

APP_POLICY_NAME = "agriguard-app-readwrite"
_BOOTSTRAP_ERRORS = (
    StorageError,
    S3Error,
    MinioAdminException,
    OSError,
    urllib3.exceptions.HTTPError,
)


class StorageBootstrapError(Exception):
    """Bootstrap refused to proceed (configuration problem or unsafe existing state)."""


class StorageBootstrapSettings(BaseSettings):
    """Root credentials, read only by this job (never by the application)."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        hide_input_in_errors=True,
    )

    MINIO_ROOT_USER: SecretStr = Field(min_length=3)
    MINIO_ROOT_PASSWORD: SecretStr = Field(min_length=8)


def build_app_policy(buckets: tuple[str, ...]) -> dict[str, Any]:
    """Least-privilege policy for the application user on the AgriGuard buckets."""
    bucket_arns = [f"arn:aws:s3:::{bucket}" for bucket in buckets]
    object_arns = [f"arn:aws:s3:::{bucket}/*" for bucket in buckets]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "s3:GetBucketLocation",
                    "s3:ListBucket",
                    "s3:ListBucketMultipartUploads",
                ],
                "Resource": bucket_arns,
            },
            {
                "Effect": "Allow",
                "Action": [
                    "s3:GetObject",
                    "s3:PutObject",
                    "s3:DeleteObject",
                    "s3:AbortMultipartUpload",
                    "s3:ListMultipartUploadParts",
                ],
                "Resource": object_arns,
            },
        ],
    }


def bucket_policy_is_private(policy_json: str) -> bool:
    """A bucket policy is acceptable only if it grants nothing (no ``Allow``)."""
    try:
        policy = json.loads(policy_json)
    except ValueError:
        return False
    if not isinstance(policy, dict):
        return False
    statements = policy.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    if not isinstance(statements, list):
        return False
    return all(
        isinstance(statement, dict) and statement.get("Effect") != "Allow"
        for statement in statements
    )


def _http_client(settings: Settings) -> urllib3.PoolManager:
    return urllib3.PoolManager(
        timeout=urllib3.Timeout(
            connect=settings.MINIO_CONNECT_TIMEOUT_SECONDS,
            read=settings.MINIO_READ_TIMEOUT_SECONDS,
        ),
        retries=urllib3.Retry(total=0),
    )


def _root_client(settings: Settings, root: StorageBootstrapSettings) -> Minio:
    return Minio(
        settings.MINIO_ENDPOINT,
        access_key=root.MINIO_ROOT_USER.get_secret_value(),
        secret_key=root.MINIO_ROOT_PASSWORD.get_secret_value(),
        secure=settings.MINIO_SECURE,
        region=settings.MINIO_REGION,
        http_client=_http_client(settings),
    )


def find_unsafe_buckets(settings: Settings, root: StorageBootstrapSettings) -> list[str]:
    """Read-only check: existing required buckets whose policy grants access."""
    client = _root_client(settings, root)
    unsafe: list[str] = []
    for bucket in settings.required_buckets():
        if not client.bucket_exists(bucket):
            continue
        try:
            policy = client.get_bucket_policy(bucket)
        except S3Error as exc:
            if exc.code == "NoSuchBucketPolicy":
                continue
            raise
        if not bucket_policy_is_private(policy):
            unsafe.append(bucket)
    return unsafe


def _ensure_app_user(settings: Settings, root: StorageBootstrapSettings, policy_name: str) -> bool:
    """Create the app user if missing and attach the managed policy. Returns created."""
    admin = MinioAdmin(
        endpoint=settings.MINIO_ENDPOINT,
        credentials=StaticProvider(
            root.MINIO_ROOT_USER.get_secret_value(),
            root.MINIO_ROOT_PASSWORD.get_secret_value(),
        ),
        region=settings.MINIO_REGION,
        secure=settings.MINIO_SECURE,
        http_client=_http_client(settings),
    )
    app_user = settings.MINIO_ACCESS_KEY.get_secret_value()
    # Only the policy this job manages is created/updated.
    admin.policy_add(policy_name, policy=build_app_policy(settings.required_buckets()))
    created = False
    try:
        admin.user_info(app_user)
    except MinioAdminException as exc:
        if "XMinioAdminNoSuchUser" not in str(exc):
            raise
        admin.user_add(app_user, settings.MINIO_SECRET_KEY.get_secret_value())
        created = True
    try:
        admin.attach_policy([policy_name], user=app_user)
    except MinioAdminException as exc:
        if "XMinioAdminPolicyChangeAlreadyApplied" not in str(exc):
            raise
    return created


async def bootstrap(
    settings: Settings,
    root: StorageBootstrapSettings,
    *,
    policy_name: str = APP_POLICY_NAME,
) -> None:
    if settings.MINIO_ACCESS_KEY.get_secret_value() == root.MINIO_ROOT_USER.get_secret_value():
        raise StorageBootstrapError(
            "MINIO_ACCESS_KEY must be a dedicated application user, not the root user"
        )

    unsafe = await asyncio.to_thread(find_unsafe_buckets, settings, root)
    if unsafe:
        raise StorageBootstrapError(
            "bucket(s) "
            + ", ".join(unsafe)
            + " already exist with a bucket policy that grants access; nothing was "
            "changed. Review and remove that policy explicitly (administrative "
            "action), then run the bootstrap again"
        )

    root_settings = settings.model_copy(
        update={
            "MINIO_ACCESS_KEY": root.MINIO_ROOT_USER,
            "MINIO_SECRET_KEY": root.MINIO_ROOT_PASSWORD,
        }
    )
    storage = MinioStorage(root_settings)
    try:
        created = await storage.initialize_buckets()
    finally:
        storage.close()
    for bucket, was_created in created.items():
        logger.info("Bucket {}: {}", bucket, "created" if was_created else "already exists")

    user_created = await asyncio.to_thread(_ensure_app_user, settings, root, policy_name)
    logger.info(
        "Application user {}; managed policy {} attached",
        "created" if user_created else "already exists (secret unchanged)",
        policy_name,
    )

    app_storage = MinioStorage(settings)
    try:
        await app_storage.verify_buckets()
    except StoragePermissionError as exc:
        raise StorageBootstrapError(
            "the application credentials were rejected; if the application user "
            "already existed with another secret, rotate it explicitly (see README)"
        ) from exc
    finally:
        app_storage.close()
    logger.info("Application credentials can access every required bucket")


def main() -> int:
    try:
        settings = get_settings()
        root = StorageBootstrapSettings()
    except ValidationError as exc:
        fields = sorted({str(err["loc"][0]) for err in exc.errors() if err["loc"]})
        logger.error("Invalid configuration for storage bootstrap: {}", ", ".join(fields))
        return 2
    setup_logging(settings)
    try:
        asyncio.run(bootstrap(settings, root))
    except StorageBootstrapError as exc:
        logger.error("Storage bootstrap refused: {}", exc)
        return 2
    except _BOOTSTRAP_ERRORS as exc:
        logger.error("Storage bootstrap failed: {}", type(exc).__name__)
        return 1
    logger.info("Storage bootstrap completed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
