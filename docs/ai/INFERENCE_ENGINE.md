# YOLO Inference Engine — AgriGuard AI Backend

Trạng thái: **IMPLEMENTED & FUNCTIONALLY TESTED tại BE-04** (engine độc lập); **tích hợp vào FastAPI application tại BE-07** (lifespan, `DetectionService`, `POST /api/v1/detections/analyze` — xem [DETECTION_WORKFLOW.md](../api/DETECTION_WORKFLOW.md)). Cấu hình inference giữ nguyên (CPU, `imgsz=640`, `conf=0.25`, `iou=0.7`, `max_det=300`).

> **Quyết định Project Owner (BE-04):** model đã được train, validate và test trong giai đoạn training. BE-04 chỉ triển khai inference engine và kiểm thử chức năng. BE-04 **không** đánh giá lại accuracy (không precision/recall/mAP), **không** benchmark hiệu năng, **không** tối ưu hay train lại model. Tài liệu này không đưa ra bất kỳ tuyên bố nào về độ chính xác của model.

## 1. Model

| Mục | Giá trị (đã kiểm chứng tại BE-04) |
|---|---|
| Checkpoint | `models/yolo/v3/best.pt` (git-ignored; không sửa, không di chuyển) |
| Kích thước | 5,444,037 bytes |
| SHA-256 | `eb51ae3ac40b2b6f7d600a84f4396303b13a3572f573a6b7174fef674bd2f59c` (giá trị được PO phê duyệt, mặc định của `AI_MODEL_SHA256`) |
| Kiến trúc | `yolo26n` (Ultralytics YOLO26, scale n) — thư mục `v3` là **phiên bản model** của dự án, không phải YOLOv3 |
| Task | `detect` |
| Class mapping | `0: ray_chong_canh` (1 class) |
| Ultralytics khi train | 8.4.182 (metadata trong checkpoint) |
| Cấu hình inference | `device=cpu`, `imgsz=640`, `conf=0.25`; `iou=0.7`, `max_det=300` (runtime defaults của Ultralytics 8.4.182, đã xác minh) |

## 2. Runtime dependencies

| Package | Version | Ghi chú |
|---|---|---|
| `ultralytics` | `==8.4.182` | Đúng phiên bản đã train checkpoint |
| `torch` | 2.16.0 (CPU) | Index CPU chính thức của PyTorch (`[[tool.uv.index]] pytorch-cpu`, explicit) — không kéo gói CUDA |
| `torchvision` | 0.29.2 (CPU) | Yêu cầu của Ultralytics; cùng index CPU |
| `pillow` | 13.0.0 | Dùng trực tiếp: validation, rendering |

Transitive đáng chú ý: `numpy`, `opencv-python`, `matplotlib`, `polars`, `scipy`… và `ultralytics-platform` → `httpx2` (xem mục 12).

## 3. Cấu trúc module

```
src/infrastructure/inference/
  __init__.py           không import torch/ultralytics, không load model
  exceptions.py         lỗi có error code ổn định (kế thừa AppException)
  schemas.py            InferenceOptions, BoundingBox, Detection, InferenceResult, ModelInfo, ...
  image_validation.py   validate_image(bytes) / read_image_file(path) -> ValidatedImage
  yolo_engine.py        YoloInferenceEngine, UltralyticsDetector (adapter), load_ultralytics_detector
  rendering.py          render_annotations(image, result) -> AnnotatedImage
scripts/model_validation/validate_inference.py   chạy engine trên ảnh local -> JSON/CSV/ảnh
```

Engine **không** phụ thuộc FastAPI router, repository, MinIO, authentication hay alert rules.

## 4. Nạp model an toàn

1. Path chỉ lấy từ `AI_MODEL_PATH` (tương đối theo project root); không nhận path từ người dùng; không tự tải model (file thiếu → `MODEL_NOT_FOUND`).
2. Tính SHA-256 và so với `AI_MODEL_SHA256`; lệch → `MODEL_INTEGRITY_ERROR`, file **không** được đưa cho loader.
3. Trước khi import Ultralytics, engine đặt `YOLO_OFFLINE=1` (không telemetry, không DNS check), `YOLO_AUTOINSTALL=false` (không tự cài package), `ULTRALYTICS_SAFE_LOAD=1`, `YOLO_VERBOSE=false`, rồi **kiểm tra lại** các cờ đó sau khi import. Nếu không ở chế độ an toàn (ví dụ Ultralytics đã được import trước với cấu hình khác) → `MODEL_LOAD_FAILED`, không fallback.
4. `ULTRALYTICS_SAFE_LOAD` nạp checkpoint bằng `torch.load(weights_only=True)` với allow-list các class model đã biết của Ultralytics/torch: **không** thực hiện full-object unpickling. Kiểm tra tĩnh tại BE-04 (chỉ parse opcode, không thực thi): pickle chỉ tham chiếu `torch.*`, `ultralytics.*`, `collections.OrderedDict`, `builtins.set`.
5. Model được load **một lần** trong `initialize()` (không tại import time, không mỗi request); kiểm tra `task == "detect"` và có đúng một class `ray_chong_canh`, nếu không → `MODEL_LOAD_FAILED` (không coi class khác là rầy).

Tác dụng phụ toàn process của Ultralytics khi được import (đã ghi nhận): thay `PIL.Image.open` bằng wrapper thử plugin HEIF, thay `torch.save`, đặt `OMP_NUM_THREADS=1` nếu chưa có, tạo file settings trong thư mục cấu hình người dùng (đặt `YOLO_CONFIG_DIR` để đổi). Validation của engine không dùng `Image.open` vì lý do này.

## 5. Interface

```python
from src.infrastructure.inference.yolo_engine import YoloInferenceEngine
from src.infrastructure.inference.rendering import render_annotations

engine = YoloInferenceEngine(settings)  # không I/O
info = await engine.initialize()  # verify + load (một lần) -> ModelInfo
result = await engine.predict(image_bytes)  # hoặc ValidatedImage; options tùy chọn
annotated = render_annotations(validated.image, result)  # bytes JPEG/PNG
engine.get_model_info()
engine.check_health()  # ModelInfo / InferenceHealth
await engine.close()
```

- `predict(image, options=None)`: `image` là `bytes` (được validate) hoặc `ValidatedImage`. `InferenceOptions(confidence_threshold=None)` — `None` = `AI_CONFIDENCE_THRESHOLD`.
- Mọi hàm async không block event loop (model chạy trong worker thread riêng).

## 6. Input validation (`image_validation.py`)

- Chỉ JPEG và PNG, nhận diện theo **signature nội dung**, không theo extension; chỉ decoder JPEG/PNG của Pillow được chạy trên dữ liệu.
- Rỗng → `INVALID_IMAGE`; hỏng/cắt cụt/không phải ảnh → `INVALID_IMAGE` (422); GIF/BMP/TIFF/WebP/ICO → `UNSUPPORTED_IMAGE_FORMAT` (415).
- Giới hạn: `MAX_UPLOAD_SIZE_MB` (bytes), `MAX_IMAGE_WIDTH`, `MAX_IMAGE_HEIGHT`, tổng pixel `MAX_IMAGE_WIDTH × MAX_IMAGE_HEIGHT` và `PIL.Image.MAX_IMAGE_PIXELS`; kiểm tra từ header **trước khi decode** (chống decompression bomb) → `IMAGE_TOO_LARGE` (413).
- Chuẩn hóa: áp dụng EXIF orientation, chuyển RGB. Bytes gốc không bị sửa. Không tải URL; `read_image_file` chỉ dành cho tooling cục bộ.

## 7. Output schemas

JSON (`model_dump(mode="json")`) dùng camelCase (ADR-030). Ví dụ cấu trúc (giá trị minh họa, không phải kết quả thật):

```json
{
  "modelVersion": "v3", "imageWidth": 1920, "imageHeight": 2560,
  "targetClassId": 0, "targetClassName": "ray_chong_canh", "confidenceThreshold": 0.25,
  "pestCount": 1, "detectionCount": 1,
  "detections": [
    {"classId": 0, "className": "ray_chong_canh", "confidence": 0.91,
     "boundingBox": {"x1": 120.0, "y1": 240.0, "x2": 150.0, "y2": 280.0}}
  ],
  "timing": {"queueMs": 0.1, "inferenceMs": 41.2}
}
```

- Bounding box: tọa độ **pixel tuyệt đối** `x1, y1, x2, y2`, gốc trên-trái, theo ảnh đã chuẩn hóa orientation, làm tròn 2 chữ số; bắt buộc hữu hạn, `x2 > x1`, `y2 > y1`, nằm trong ảnh.
- `confidence` trong [0, 1] và ≥ ngưỡng đã dùng. Detections sắp xếp theo confidence giảm dần.
- Schema tự kiểm tra tính nhất quán; output model vi phạm → `INFERENCE_INVALID_OUTPUT` (không bị lọc ngầm).
- `timing` chỉ phục vụ log/hiển thị, không phải benchmark.

## 8. Ngữ nghĩa đếm

- `pestCount` = số detection hợp lệ của class mục tiêu `ray_chong_canh` trên **một ảnh**.
- Không cộng confidence, không đếm class khác (`detectionCount` gồm mọi class), không cộng dồn giữa các ảnh, không tracking, không áp ngưỡng cảnh báo.
- Số rầy **mới phát sinh** giữa hai lần chụp là phép tính nghiệp vụ (Detection/Monitoring service, BE-07), không phải output của engine.
- Inference thành công với 0 detection là kết quả hợp lệ (`pestCount = 0`); inference thất bại luôn raise lỗi, không bao giờ trả danh sách rỗng.

## 9. Annotated image (`rendering.py`)

`render_annotations(image, result, image_format="JPEG"|"PNG")` vẽ trên **bản sao**: box đỏ cho class mục tiêu, nhãn `class confidence`, tổng `ray_chong_canh: N` ở góc trên-trái. Giữ nguyên kích thước ảnh đã chuẩn hóa; chỉ vẽ detections có trong `result`. Trả `AnnotatedImage` (bytes + media type), không nhúng vào JSON. Font: font đóng gói sẵn của Pillow (không tải font như plotting của Ultralytics). BE-07: ảnh annotated được upload vào bucket detections (`annotated/…`); lỗi render/upload không làm hỏng kết quả (`annotatedImageRef = null`).

## 10. Lỗi

| Exception | Error code | HTTP |
|---|---|---|
| `InvalidImageError` | `INVALID_IMAGE` | 422 |
| `UnsupportedImageFormatError` | `UNSUPPORTED_IMAGE_FORMAT` | 415 |
| `ImageTooLargeError` | `IMAGE_TOO_LARGE` | 413 |
| `ModelNotFoundError` | `MODEL_NOT_FOUND` | 500 |
| `ModelIntegrityError` | `MODEL_INTEGRITY_ERROR` | 500 |
| `ModelLoadError` | `MODEL_LOAD_FAILED` | 500 |
| `UnsupportedDeviceError` | `UNSUPPORTED_DEVICE` | 500 |
| `ModelNotReadyError` | `MODEL_NOT_READY` | 503 + `Retry-After` |
| `InferenceBusyError` | `INFERENCE_BUSY` | 503 + `Retry-After` |
| `InferenceTimeoutError` | `INFERENCE_TIMEOUT` | 503 + `Retry-After` |
| `InferenceExecutionError` | `INFERENCE_FAILED` | 500 |
| `InvalidModelOutputError` | `INFERENCE_INVALID_OUTPUT` | 500 |
| `InferenceEngineClosedError` | `INFERENCE_ENGINE_CLOSED` | 503 |

Thông điệp an toàn (không path, không stack trace, không text thư viện); chi tiết và traceback chỉ ghi server log.

## 11. Lifecycle và concurrency

- Trạng thái: `UNINITIALIZED → LOADING → READY | FAILED → CLOSING → CLOSED`. Chỉ `READY` khi model load thành công; `predict` ở trạng thái khác → `MODEL_NOT_READY` / `INFERENCE_ENGINE_CLOSED`. `initialize()` sau `FAILED` có thể thử lại.
- Một model instance, một worker thread: model **không bao giờ** chạy 2 ảnh cùng lúc (`AI_MAX_CONCURRENCY` chỉ hỗ trợ 1).
- Hàng đợi giới hạn: tối đa `1 + AI_MAX_PENDING_REQUESTS` request (đang chạy + chờ); vượt → `INFERENCE_BUSY` ngay (fail-fast).
- `AI_INFERENCE_TIMEOUT_SECONDS`: tổng thời gian caller chờ (xếp hàng + chạy). Timeout/cancel: request còn trong hàng đợi bị hủy, không chạy; inference **đang chạy không thể bị ngắt** — nó chạy xong trong worker thread và giữ slot tới khi xong.
- `close()`: từ chối việc mới, hủy việc đang chờ (`INFERENCE_ENGINE_CLOSED`), đợi việc đang chạy xong, giải phóng model.

## 12. Hạn chế đã biết

- `httpx2` được cài như transitive của `ultralytics` (`ultralytics-platform`, chỉ import lazy cho tính năng cloud; engine không dùng). Hệ quả: Starlette `TestClient` trong test tự chuyển sang `httpx2` — mâu thuẫn quyết định AUD-039 (BE-02); cần PO quyết định (xem báo cáo BE-04).
- Docker image hiện cài torch/ultralytics nhưng **không** chứa checkpoint (`.dockerignore`) và chưa chạy inference; `opencv-python` cần thư viện hệ thống (libGL) khi được import trong image slim — BE-07: runtime image cài `libgl1 libglib2.0-0 libsm6 libice6 libx11-6 libxext6 libxcb1` (theo `ldd`), backend mount model read-only; inference trong container VERIFIED.
- Chưa đo latency/memory (ngoài phạm vi theo quyết định PO); `timing` chỉ để hiển thị.

## 13. Chạy trên ảnh local

```bash
uv sync --locked --group dev
# Toàn bộ thư mục (ảnh JPEG/PNG, không đệ quy)
uv run python -m scripts.model_validation.validate_inference --input datasets/test/images --output artifacts/be04
# Một ảnh
uv run python -m scripts.model_validation.validate_inference --input "datasets/test/images/V1 B01 20260906 01.jpg" --output artifacts/be04_single
```

Output: `inference_results.json` (model info + kết quả từng ảnh), `inference_results.csv` (một dòng/ảnh), `annotated_images/<tên>_annotated.jpg`. Exit code: 0 mọi ảnh thành công, 1 có ảnh lỗi, 2 không khởi tạo được engine. Script đọc settings như ứng dụng (`.env`/biến môi trường); chỉ dùng nhóm AI và giới hạn ảnh; không kết nối PostgreSQL/MinIO. `datasets/` và `artifacts/` đã git-ignore.

## 14. Automated tests

```bash
uv run pytest                                  # unit + mocked (gồm 53 unit + 30 mocked của inference)
uv run pytest -m real_model                    # checkpoint thật + 10 ảnh local (CPU, không cần dịch vụ)
uv run pytest tests/unit/test_inference_units.py tests/integration/test_inference_mocked.py
```

`real_model` FAIL (không skip) khi thiếu checkpoint hoặc ảnh. Không test nào đánh giá accuracy hay đo hiệu năng.

## 15. Tích hợp Detection Service (BE-07 — IMPLEMENTED)

1. Lifespan tạo một `YoloInferenceEngine`, gọi `initialize()` khi `AI_ENABLED=true` (chặn trong settings đã bỏ ở BE-07), `close()` khi shutdown; readiness đọc `check_health()`.
2. Service nhận upload `multipart/form-data` (D03) → `validate_image(bytes)` → lưu ảnh gốc vào MinIO → `engine.predict(validated)` → `render_annotations` → lưu ảnh kết quả vào MinIO → lưu metadata + detections vào PostgreSQL (transaction của service; xóa object best-effort khi DB lỗi).
3. Router ánh xạ lỗi qua `AppException` sẵn có (mục 10). Engine không biết HTTP, DB, MinIO hay user.
