"""REAL_MINIO_INTEGRATION: non-destructive storage bootstrap (AUD-054).

Runs only against the MinIO of the isolated agriguard-test stack. Every test
uses its own buckets (``agriguard-test-bs-<id>-*``), application user and
managed policy, so the real test buckets and the default application user are
never touched. Everything a test creates is removed afterwards with the test
root credentials. No public policy is ever applied to a non-test bucket.
"""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from minio import Minio
from minio.credentials.providers import StaticProvider
from minio.error import MinioAdminException, S3Error
from minio.minioadmin import MinioAdmin
from pydantic import SecretStr

from configs.settings import Settings
from src.infrastructure.storage.bootstrap import (
    StorageBootstrapError,
    StorageBootstrapSettings,
    bootstrap,
    find_unsafe_buckets,
)
from src.infrastructure.storage.minio_storage import MinioStorage
from tests.support import load_test_env, real_settings

pytestmark = pytest.mark.real_minio

PAYLOAD = b"existing object that must survive the bootstrap"


@dataclass
class Scenario:
    settings: Settings
    root: StorageBootstrapSettings
    root_client: Minio
    admin: MinioAdmin
    policy_name: str
    app_user: str
    app_secret: str

    @property
    def buckets(self) -> tuple[str, ...]:
        return self.settings.required_buckets()

    def app_client(self, secret: str | None = None) -> Minio:
        return Minio(
            self.settings.MINIO_ENDPOINT,
            access_key=self.app_user,
            secret_key=secret or self.app_secret,
            secure=self.settings.MINIO_SECURE,
            region=self.settings.MINIO_REGION,
        )

    def policy_of(self, bucket: str) -> str | None:
        try:
            return self.root_client.get_bucket_policy(bucket)
        except S3Error as exc:
            if exc.code == "NoSuchBucketPolicy":
                return None
            raise

    def user_exists(self) -> bool:
        try:
            self.admin.user_info(self.app_user)
        except MinioAdminException as exc:
            if "XMinioAdminNoSuchUser" in str(exc):
                return False
            raise
        return True


def _public_read_policy(bucket: str) -> str:
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"AWS": ["*"]},
                    "Action": ["s3:GetObject"],
                    "Resource": [f"arn:aws:s3:::{bucket}/*"],
                }
            ],
        }
    )


def _deny_only_policy(bucket: str) -> str:
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Deny",
                    "Principal": {"AWS": ["*"]},
                    "Action": ["s3:DeleteBucket"],
                    "Resource": [f"arn:aws:s3:::{bucket}"],
                }
            ],
        }
    )


@pytest.fixture
def scenario() -> Iterator[Scenario]:
    env = load_test_env()
    base = real_settings()
    run_id = uuid.uuid4().hex[:8]
    name = f"agriguard-test-bs-{run_id}"
    app_secret = uuid.uuid4().hex
    settings = base.model_copy(
        update={
            "MINIO_BUCKET_ORIGINALS": f"{name}-originals",
            "MINIO_BUCKET_DETECTIONS": f"{name}-detections",
            "MINIO_BUCKET_REPORTS": f"{name}-reports",
            "MINIO_ACCESS_KEY": SecretStr(name),
            "MINIO_SECRET_KEY": SecretStr(app_secret),
        }
    )
    root = StorageBootstrapSettings(
        _env_file=None,
        MINIO_ROOT_USER=env["MINIO_ROOT_USER"],
        MINIO_ROOT_PASSWORD=env["MINIO_ROOT_PASSWORD"],
    )
    root_client = Minio(
        base.MINIO_ENDPOINT,
        access_key=env["MINIO_ROOT_USER"],
        secret_key=env["MINIO_ROOT_PASSWORD"],
        secure=base.MINIO_SECURE,
        region=base.MINIO_REGION,
    )
    admin = MinioAdmin(
        endpoint=base.MINIO_ENDPOINT,
        credentials=StaticProvider(env["MINIO_ROOT_USER"], env["MINIO_ROOT_PASSWORD"]),
        region=base.MINIO_REGION,
        secure=base.MINIO_SECURE,
    )
    item = Scenario(settings, root, root_client, admin, name, name, app_secret)
    yield item
    # Cleanup: only what this test created (its own buckets, user and policy).
    for bucket in item.buckets:
        assert bucket.startswith("agriguard-test-bs-")
        if not root_client.bucket_exists(bucket):
            continue
        for obj in root_client.list_objects(bucket, recursive=True):
            if obj.object_name:
                root_client.remove_object(bucket, obj.object_name)
        if item.policy_of(bucket) is not None:
            root_client.delete_bucket_policy(bucket)
        root_client.remove_bucket(bucket)
    if item.user_exists():
        admin.user_remove(item.app_user)
    try:
        admin.policy_remove(item.policy_name)
    except MinioAdminException as exc:
        if "XMinioAdminNoSuchPolicy" not in str(exc):
            raise


async def _bootstrap(item: Scenario) -> None:
    await bootstrap(item.settings, item.root, policy_name=item.policy_name)


def _put(client: Minio, bucket: str, key: str) -> None:
    client.put_object(bucket, key, io.BytesIO(PAYLOAD), len(PAYLOAD))


def _read(client: Minio, bucket: str, key: str) -> bytes:
    response = client.get_object(bucket, key)
    try:
        return response.read()
    finally:
        response.close()
        response.release_conn()


async def test_first_bootstrap_creates_private_buckets_and_user(scenario: Scenario) -> None:
    assert not any(scenario.root_client.bucket_exists(b) for b in scenario.buckets)
    assert not scenario.user_exists()

    await _bootstrap(scenario)

    for bucket in scenario.buckets:
        assert scenario.root_client.bucket_exists(bucket)
        assert scenario.policy_of(bucket) is None  # private: no bucket policy
    assert scenario.user_exists()
    app = scenario.app_client()
    _put(app, scenario.buckets[0], "first/object.bin")
    assert _read(app, scenario.buckets[0], "first/object.bin") == PAYLOAD
    storage = MinioStorage(scenario.settings)
    assert (await storage.check_health()).status == "up"
    storage.close()


async def test_second_bootstrap_changes_nothing(scenario: Scenario) -> None:
    await _bootstrap(scenario)
    app = scenario.app_client()
    _put(app, scenario.buckets[1], "second/object.bin")

    await _bootstrap(scenario)

    assert _read(app, scenario.buckets[1], "second/object.bin") == PAYLOAD
    assert all(scenario.policy_of(b) is None for b in scenario.buckets)
    # The existing user kept its secret: the original credentials still work.
    assert scenario.app_client().bucket_exists(scenario.buckets[0])


async def test_existing_private_bucket_and_object_are_kept(scenario: Scenario) -> None:
    originals, detections, _ = scenario.buckets
    scenario.root_client.make_bucket(originals)
    _put(scenario.root_client, originals, "kept/object.bin")
    scenario.root_client.make_bucket(detections)
    scenario.root_client.set_bucket_policy(detections, _deny_only_policy(detections))
    deny_policy = scenario.policy_of(detections)

    await _bootstrap(scenario)

    assert _read(scenario.app_client(), originals, "kept/object.bin") == PAYLOAD
    assert scenario.policy_of(originals) is None
    assert scenario.policy_of(detections) == deny_policy  # never rewritten
    assert all(scenario.root_client.bucket_exists(b) for b in scenario.buckets)


async def test_unsafe_existing_policy_is_refused_and_left_untouched(scenario: Scenario) -> None:
    originals = scenario.buckets[0]
    scenario.root_client.make_bucket(originals)
    _put(scenario.root_client, originals, "kept/object.bin")
    scenario.root_client.set_bucket_policy(originals, _public_read_policy(originals))
    policy_before = scenario.policy_of(originals)
    assert policy_before is not None
    assert find_unsafe_buckets(scenario.settings, scenario.root) == [originals]

    with pytest.raises(StorageBootstrapError, match="nothing was changed"):
        await _bootstrap(scenario)

    # Policy preserved exactly, object preserved, nothing else created.
    assert scenario.policy_of(originals) == policy_before
    assert _read(scenario.root_client, originals, "kept/object.bin") == PAYLOAD
    assert not any(scenario.root_client.bucket_exists(b) for b in scenario.buckets[1:])
    assert not scenario.user_exists()
    with pytest.raises(MinioAdminException):
        scenario.admin.policy_info(scenario.policy_name)

    # Second attempt: still refused, still unchanged (no silent remediation).
    with pytest.raises(StorageBootstrapError):
        await _bootstrap(scenario)
    assert scenario.policy_of(originals) == policy_before


async def test_wrong_root_credentials_are_denied_without_changes(scenario: Scenario) -> None:
    wrong_root = StorageBootstrapSettings(
        _env_file=None,
        MINIO_ROOT_USER=scenario.root.MINIO_ROOT_USER.get_secret_value(),
        MINIO_ROOT_PASSWORD="not-the-root-password",
    )
    with pytest.raises(S3Error) as denied:
        await bootstrap(scenario.settings, wrong_root, policy_name=scenario.policy_name)
    assert denied.value.code in {"SignatureDoesNotMatch", "InvalidAccessKeyId", "AccessDenied"}
    assert not any(scenario.root_client.bucket_exists(b) for b in scenario.buckets)
    assert not scenario.user_exists()


async def test_existing_user_with_other_secret_is_not_overwritten(scenario: Scenario) -> None:
    original_secret = uuid.uuid4().hex
    scenario.admin.user_add(scenario.app_user, original_secret)

    with pytest.raises(StorageBootstrapError, match="rotate it explicitly"):
        await _bootstrap(scenario)

    # The secret was not changed: the original one still authenticates.
    assert scenario.app_client(original_secret).bucket_exists(scenario.buckets[0])
    with pytest.raises(S3Error):
        scenario.app_client().bucket_exists(scenario.buckets[0])


async def test_concurrent_bootstraps_converge(scenario: Scenario) -> None:
    results = await asyncio.gather(
        *(_bootstrap(scenario) for _ in range(4)), return_exceptions=True
    )
    assert [r for r in results if isinstance(r, BaseException)] == []
    for bucket in scenario.buckets:
        assert scenario.root_client.bucket_exists(bucket)
        assert scenario.policy_of(bucket) is None
    assert scenario.app_client().bucket_exists(scenario.buckets[2])
