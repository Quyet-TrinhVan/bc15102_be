"""Run the real inference engine on local images and write JSON/CSV/annotated outputs.

Functional check only: no accuracy metrics, no benchmark. The model path comes
from settings (``AI_MODEL_PATH``, checked against ``AI_MODEL_SHA256``), never
from the command line. Input images are read, never modified.

Usage (from the project root)::

    uv run python -m scripts.model_validation.validate_inference \\
        --input datasets/test/images --output artifacts/be04

Exit codes: 0 every image succeeded, 1 at least one image failed,
2 the engine could not be initialized.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from configs.exceptions import AppException
from configs.logging_settings import setup_logging
from configs.settings import Settings, get_settings
from src.infrastructure.inference.image_validation import ImageLimits, read_image_file
from src.infrastructure.inference.rendering import render_annotations
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png"})
CSV_FIELDS = (
    "filename",
    "status",
    "error_code",
    "image_width",
    "image_height",
    "pest_count",
    "detection_count",
    "max_confidence",
    "inference_ms",
    "annotated_image",
    "detections",
)


def collect_images(inputs: Sequence[Path]) -> list[Path]:
    """Image files given directly or found (non-recursively) in given directories."""
    found: list[Path] = []
    for item in inputs:
        if item.is_dir():
            found.extend(sorted(p for p in item.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES))
        else:
            found.append(item)
    return found


async def process(
    engine: YoloInferenceEngine, images: Sequence[Path], output: Path, limits: ImageLimits
) -> list[dict[str, Any]]:
    annotated_dir = output / "annotated_images"
    records: list[dict[str, Any]] = []
    for path in images:
        record: dict[str, Any] = {"filename": path.name, "status": "FAILED", "errorCode": None}
        try:
            image = await asyncio.to_thread(read_image_file, path, limits)
            result = await engine.predict(image)
            annotated = await asyncio.to_thread(render_annotations, image.image, result)
            target = annotated_dir / f"{path.stem}_annotated.jpg"
            await asyncio.to_thread(target.write_bytes, annotated.content)
            record.update(
                status="SUCCESS",
                annotatedImage=target.relative_to(output).as_posix(),
                imageFormat=image.info.format,
                imageSha256=image.info.sha256,
                result=result.model_dump(mode="json"),
            )
        except AppException as exc:
            record["errorCode"] = exc.error_code.value
            logger.warning("{}: {}", path.name, exc.error_code.value)
        records.append(record)
        logger.info(
            "{}: {} (pestCount={})",
            path.name,
            record["status"],
            record.get("result", {}).get("pestCount"),
        )
    return records


def write_outputs(output: Path, records: list[dict[str, Any]], model: dict[str, Any]) -> None:
    summary = {
        "generatedAt": datetime.now(UTC).isoformat(),
        "note": "Functional inference output; not an accuracy or performance evaluation.",
        "model": model,
        "imagesAttempted": len(records),
        "imagesSucceeded": sum(1 for r in records if r["status"] == "SUCCESS"),
        "results": records,
    }
    (output / "inference_results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with (output / "inference_results.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for record in records:
            result = record.get("result") or {}
            detections = result.get("detections", [])
            writer.writerow(
                {
                    "filename": record["filename"],
                    "status": record["status"],
                    "error_code": record["errorCode"] or "",
                    "image_width": result.get("imageWidth", ""),
                    "image_height": result.get("imageHeight", ""),
                    "pest_count": result.get("pestCount", ""),
                    "detection_count": result.get("detectionCount", ""),
                    "max_confidence": (
                        round(max(d["confidence"] for d in detections), 4) if detections else ""
                    ),
                    "inference_ms": result.get("timing", {}).get("inferenceMs", ""),
                    "annotated_image": record.get("annotatedImage", ""),
                    "detections": json.dumps(detections, ensure_ascii=False) if result else "",
                }
            )


async def run(settings: Settings, images: Sequence[Path], output: Path) -> int:
    engine = YoloInferenceEngine(settings)
    try:
        info = await engine.initialize()
    except AppException as exc:
        logger.error("Inference engine could not be initialized: {}", exc.error_code.value)
        await engine.close()
        return 2
    try:
        records = await process(engine, images, output, ImageLimits.from_settings(settings))
    finally:
        await engine.close()
    await asyncio.to_thread(write_outputs, output, records, info.model_dump(mode="json"))
    failed = sum(1 for r in records if r["status"] != "SUCCESS")
    logger.info("{} image(s) attempted, {} failed; outputs in {}", len(records), failed, output)
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--input", type=Path, nargs="+", required=True, help="Image files and/or directories"
    )
    parser.add_argument("--output", type=Path, default=Path("artifacts/be04"))
    args = parser.parse_args(argv)
    settings = get_settings()
    setup_logging(settings)
    images = collect_images(args.input)
    if not images:
        logger.error("No JPEG/PNG images found in the given input")
        return 1
    (args.output / "annotated_images").mkdir(parents=True, exist_ok=True)
    return asyncio.run(run(settings, images, args.output))


if __name__ == "__main__":
    sys.exit(main())
