"""Unit: the local validation script (file collection, outputs, failure exit codes)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.model_validation.validate_inference import collect_images, run, write_outputs
from tests.support import unit_settings

pytestmark = pytest.mark.unit


def test_collect_images_filters_by_suffix_and_keeps_files(tmp_path: Path) -> None:
    for name in ("b.JPG", "a.png", "c.jpeg", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "d.jpg").write_bytes(b"x")
    explicit = tmp_path / "notes.txt"
    found = collect_images([tmp_path, explicit])
    assert [p.name for p in found] == ["a.png", "b.JPG", "c.jpeg", "notes.txt"]


def test_outputs_keep_failures_without_invented_results(tmp_path: Path) -> None:
    records: list[dict[str, Any]] = [
        {
            "filename": "ok.jpg",
            "status": "SUCCESS",
            "errorCode": None,
            "annotatedImage": "annotated_images/ok_annotated.jpg",
            "result": {
                "imageWidth": 10,
                "imageHeight": 8,
                "pestCount": 1,
                "detectionCount": 1,
                "timing": {"queueMs": 0.0, "inferenceMs": 3.0},
                "detections": [{"classId": 0, "confidence": 0.8}],
            },
        },
        {"filename": "bad.jpg", "status": "FAILED", "errorCode": "INVALID_IMAGE"},
    ]
    write_outputs(tmp_path, records, {"modelVersion": "v3"})
    summary = json.loads((tmp_path / "inference_results.json").read_text(encoding="utf-8"))
    assert (summary["imagesAttempted"], summary["imagesSucceeded"]) == (2, 1)
    assert "accuracy" in summary["note"]  # states it is NOT an accuracy evaluation
    with (tmp_path / "inference_results.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["pest_count"] == "1" and rows[0]["max_confidence"] == "0.8"
    assert rows[1]["status"] == "FAILED" and rows[1]["error_code"] == "INVALID_IMAGE"
    assert rows[1]["pest_count"] == "" and rows[1]["detections"] == ""


async def test_missing_model_exits_with_2(tmp_path: Path) -> None:
    image = tmp_path / "x.jpg"
    image.write_bytes(b"x")
    settings = unit_settings(AI_MODEL_PATH=str(tmp_path / "absent.pt"))
    assert await run(settings, [image], tmp_path / "out") == 2
    assert not (tmp_path / "out" / "inference_results.json").exists()
