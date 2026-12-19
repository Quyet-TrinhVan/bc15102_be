"""Explicit import of the demo sample images into MinIO (BE-07, Owner decision D04).

Usage (development MinIO from .env)::

    uv run python -m scripts.import_sample_images

Isolated test stack::

    uv run --env-file .env.test python -m scripts.import_sample_images

Reads the Project Owner's real trap photos from ``datasets/test/images`` (or
``--source DIR``), validates each one by content (JPEG/PNG, size and pixel limits,
the same validation as uploads), and stores it in the private originals bucket as
``samples/<sha256>.<jpg|png>`` plus the catalog ``samples/manifest.json``
(see ``src/modules/detections/samples.py``).

Rules:
- Never runs at application startup; refused when ``APP_ENV=production``.
- Idempotent: an object already holding the same content is kept; the manifest is
  only rewritten when an entry is added. Nothing is deleted or overwritten with
  other content; local files are only read.
- No inference, no database writes, no prediction files: samples have no result
  until a user analyses them (real inference through the API).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from configs.settings import PROJECT_ROOT, Settings, get_settings
from src.infrastructure.inference.exceptions import ImageError, ImageTooLargeError
from src.infrastructure.inference.image_validation import ImageLimits, validate_image
from src.infrastructure.storage.exceptions import StorageObjectNotFoundError
from src.infrastructure.storage.minio_storage import MinioStorage
from src.modules.detections.samples import (
    MANIFEST_KEY,
    SampleEntry,
    object_key_for,
    parse_manifest,
    render_manifest,
    sample_id_for,
)

DEFAULT_SOURCE = PROJECT_ROOT / "datasets" / "test" / "images"
_SUFFIXES = frozenset({".jpg", ".jpeg", ".png"})
_CONTENT_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png"}


class ImportRefused(RuntimeError):
    """The import cannot run safely (production, unreadable manifest, key conflict)."""


@dataclass(slots=True)
class ImportReport:
    files: int = 0
    uploaded: int = 0
    already_present: int = 0
    invalid: list[str] = field(default_factory=list)
    manifest_updated: bool = False
    catalog_size: int = 0
    sample_ids: list[str] = field(default_factory=list)


def candidate_files(source: Path) -> list[Path]:
    """Regular image files directly in ``source`` (no symlinks, no recursion), sorted."""
    if not source.is_dir():
        raise ImportRefused(f"Sample directory not found: {source.name}")
    return sorted(
        path
        for path in source.iterdir()
        if path.suffix.lower() in _SUFFIXES and path.is_file() and not path.is_symlink()
    )


async def _existing_manifest(storage: MinioStorage, bucket: str) -> tuple[list[SampleEntry], bytes]:
    try:
        data = await storage.get_bytes(bucket, MANIFEST_KEY)
    except StorageObjectNotFoundError:
        return [], b""
    try:
        return parse_manifest(data), data
    except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
        raise ImportRefused("The existing sample manifest is invalid; fix it explicitly.") from exc


async def import_samples(
    storage: MinioStorage, settings: Settings, source: Path = DEFAULT_SOURCE
) -> ImportReport:
    if settings.is_production:
        raise ImportRefused("The sample import never runs when APP_ENV=production.")
    bucket = settings.MINIO_BUCKET_ORIGINALS
    limits = ImageLimits.from_settings(settings)
    report = ImportReport()
    entries, previous = await _existing_manifest(storage, bucket)
    by_id = {entry.id: entry for entry in entries}
    for path in candidate_files(source):
        report.files += 1
        if path.stat().st_size > limits.max_bytes:
            report.invalid.append(f"{path.name}: {ImageTooLargeError.default_error_code.value}")
            continue
        data = path.read_bytes()  # validated and uploaded bytes are the same
        try:
            validated = await asyncio.to_thread(validate_image, data, limits)
        except ImageError as exc:
            report.invalid.append(f"{path.name}: {exc.error_code.value}")
            continue
        info = validated.info
        content_type = _CONTENT_TYPES[info.format]
        key = object_key_for(info.sha256, content_type)
        try:
            stored = await storage.stat_object(bucket, key)
        except StorageObjectNotFoundError:
            stored = None
        if stored is None:
            await storage.put_bytes(bucket, key, data, content_type=content_type)
            report.uploaded += 1
        elif stored.sha256 != info.sha256:
            raise ImportRefused(f"Object {key} exists with other content; not overwritten.")
        else:
            report.already_present += 1
        sample_id = sample_id_for(info.sha256)
        report.sample_ids.append(sample_id)
        by_id.setdefault(
            sample_id,
            SampleEntry(
                id=sample_id,
                sha256=info.sha256,
                key=key,
                file_name=path.name,
                content_type=content_type,
                size_bytes=info.size_bytes,
                width=info.width,
                height=info.height,
            ),
        )
    manifest = render_manifest(list(by_id.values()))
    if manifest != previous:
        await storage.put_bytes(bucket, MANIFEST_KEY, manifest, content_type="application/json")
        report.manifest_updated = True
    report.catalog_size = len(by_id)
    return report


async def _main(settings: Settings, source: Path) -> int:
    storage = MinioStorage(settings)
    try:
        report = await import_samples(storage, settings, source)
    except ImportRefused as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    finally:
        storage.close()
    print(f"env={settings.APP_ENV} bucket={settings.MINIO_BUCKET_ORIGINALS} prefix=samples/")
    print(
        f"files={report.files} uploaded={report.uploaded} "
        f"already_present={report.already_present} invalid={len(report.invalid)} "
        f"manifest_updated={report.manifest_updated} catalog_size={report.catalog_size}"
    )
    for line in report.invalid:
        print(f"invalid: {line}", file=sys.stderr)
    return 1 if report.invalid else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help="Directory with the sample images (default: datasets/test/images).",
    )
    args = parser.parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_url=False):
            print(f"Invalid settings: {error['msg']}", file=sys.stderr)
        return 2
    if settings.is_production:
        print("Refused: the sample import never runs when APP_ENV=production.", file=sys.stderr)
        return 2
    source: Path = args.source
    return asyncio.run(_main(settings, source))


if __name__ == "__main__":
    raise SystemExit(main())
