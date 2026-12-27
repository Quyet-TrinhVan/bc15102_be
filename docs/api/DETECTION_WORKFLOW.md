# Detection Workflow, Storage Contract & Alert Workflow — AgriGuard AI

> **Trạng thái:** §2–§8 **IMPLEMENTED** ở BE-07 (detection, ảnh, monitoring — ACCEPTED); §9 alert
> workflow **IMPLEMENTED** ở BE-08 (IN_REVIEW; quyết định PO D02–D04, D08; §9.2 viết lại — xem đính
> chính BE-08 bên dưới). Schema database IMPLEMENTED (BE-05, sửa theo OD-09/OD-12 bằng
> migration `7c3e91d2a4b6` ở BE-06); BE-07 không đổi schema. Quyết định PO áp dụng: OD-10/D03 (proxy
> ảnh qua backend), OD-11/D08 (bỏ bản nháp thủ công), OD-12/D05 (trùng ảnh theo phiên bẫy), OD-13/D06
> (`python-multipart`), OD-05 (ngưỡng DEMO_DEFAULT 0/3/5/7), D02 (không đồng bộ thiết bị), D04 (10 ảnh
> mẫu thật), D07 (monitoring tính từ detection đã lưu).
>
> **BE-10A.1 (IN_REVIEW):** quan sát lịch sử DEMO — xem §10 (migration `951482655c72`).
>
> **Đính chính tại BE-07 (theo prompt BE-07, ưu tiên hơn bản PLANNED trước đây):** (1) upload thủ
> công **không** cập nhật `stations.last_sync_at`/`sync_status` (trước đây bước 7 ghi `SYNCED`);
> (2) quan sát chỉ gồm `VERIFIED`/`ADJUSTED` — `PENDING` không phải quan sát (trước đây §8 tính cả
> `PENDING`), nên trap count = `verified_count`.
>
> Liên quan: [API_SPECIFICATION.md](API_SPECIFICATION.md) (DET-*, MON-*, ALT-*),
> [DATABASE_DESIGN.md](../architecture/DATABASE_DESIGN.md),
> [INFERENCE_ENGINE.md](../ai/INFERENCE_ENGINE.md).

## 1. Tóm tắt quyết định

| Chủ đề | Quyết định |
|---|---|
| Mô hình xử lý | **Đồng bộ** request–response; không queue, không Celery (ADR-019). Một ảnh / request |
| Upload | `multipart/form-data` (`python-multipart` được PO chấp thuận tại BE-07 — OD-13) — thay data URL base64 của frontend |
| Luồng người dùng | Giữ luồng 2 bước của frontend: **analyze** (tạo kết quả nháp `PENDING`) → **confirm** (xác minh `VERIFIED`/`ADJUSTED`/`REJECTED`) hoặc **discard** |
| Lưu trữ | Ảnh gốc → bucket `MINIO_BUCKET_ORIGINALS`; ảnh annotated → `MINIO_BUCKET_DETECTIONS`; PostgreSQL chỉ lưu metadata + object key |
| Inference thất bại | Trả lỗi; **không lưu** bản ghi; xóa object đã tải lên (best-effort). Không bao giờ trả kết quả giả hay danh sách rỗng |
| Inference lại | Không (1 ảnh : 1 detection) |
| Trùng ảnh | `(trap_session_id, sha256)` duy nhất (OD-12); gửi lại ảnh có kết quả nháp → trả lại kết quả đó (idempotent); ảnh đã xác minh → 409. Cùng ảnh ở phiên bẫy khác được phép |
| Cảnh báo | Đánh giá khi **confirm** (như frontend mock), không khi analyze |
| Ảnh cho trình duyệt | URL ngắn hạn sinh khi trả response — proxy backend với token ký ngắn hạn (OD-10, §6); không lưu URL |

## 2. Điều kiện tiên quyết (BE-07)

- `AI_ENABLED=true` và engine `READY` (load một lần trong lifespan — ADR-017). `AI_ENABLED=false` →
  `503 AI_DISABLED`; bật nhưng model không sẵn sàng (thiếu checkpoint, SHA-256 sai…) → `503
  MODEL_NOT_READY`, app vẫn chạy và readiness báo `ai: down`. Không bao giờ có kết quả giả.
- Storage sẵn sàng (bucket private đã bootstrap).
- Trạm tồn tại và có phiên bẫy chứa `capturedAt` (thường là phiên `ACTIVE`).
- Người dùng có quyền `detection:run` (analyze, discard) / `detection:verify` (confirm).

## 3. Analyze: upload → inference → lưu

```mermaid
sequenceDiagram
    autonumber
    participant FE as Frontend
    participant API as Router (DET-02)
    participant SVC as DetectionService
    participant ST as MinioStorage
    participant ENG as YoloInferenceEngine
    participant DB as PostgreSQL
    FE->>API: POST /detections/analyze (multipart: file, stationId, capturedAt?)
    API->>SVC: analyze(bytes, station_id, captured_at, actor)
    SVC->>SVC: validate_image (size, magic bytes, dims, EXIF) + sha256
    SVC->>DB: tx0 (read-only): station, trap session chứa captured_at, ảnh trùng (trap session, sha256)
    alt ảnh trùng, kết quả còn PENDING
        SVC-->>API: kết quả đã có (200, idempotent)
    end
    SVC->>ST: put original (originals bucket)
    SVC->>ENG: predict(ValidatedImage)
    alt inference lỗi / bận / timeout
        SVC->>ST: delete original (best-effort)
        SVC-->>API: 5xx (không lưu gì)
    end
    SVC->>SVC: render_annotations
    SVC->>ST: put annotated (detections bucket) — lỗi thì bỏ qua (annotated = NULL)
    SVC->>DB: tx1: lock station, re-check session, INSERT trap_images, detections, detection_boxes, activities
    alt DB lỗi
        SVC->>ST: delete original + annotated (best-effort, log object keys)
        SVC-->>API: 5xx
    end
    SVC-->>API: AnalyzeImageResult (URL ngắn hạn)
    API-->>FE: 201 Created
```

Chi tiết từng bước:

1. **Nhận request.** Router kiểm tra `Content-Length` (thiếu → 411, vượt giới hạn → 413 trước khi
   đọc body), rồi đọc `file` **hoặc** `sampleId` (đúng một nguồn), `stationId` (bắt buộc),
   `capturedAt` (tùy chọn, ISO 8601 có offset; không được ở tương lai quá 5 phút). Không dùng tên tệp
   làm đường dẫn. Ảnh mẫu (`sampleId`) được đọc từ `samples/<sha256>.jpg`, kiểm tra SHA-256 và
   **sao chép** sang object `trap-images/…` mới — discard không bao giờ xóa ảnh mẫu.
2. **Validation** (`image_validation.validate_image`, không dùng `Image.open`): ảnh rỗng/hỏng → `422
   INVALID_IMAGE`; định dạng ảnh khác JPEG/PNG → `415 UNSUPPORTED_IMAGE_FORMAT`; quá dung lượng/kích
   thước/pixel → `413 IMAGE_TOO_LARGE`. Áp EXIF orientation; `width/height` lưu là kích thước sau xoay.
   Tính SHA-256 của bytes gốc.
3. **Đọc trạng thái (tx0, chỉ đọc).** Trạm không tồn tại → `404`. Tìm phiên bẫy của trạm có
   `started_at <= captured_at < coalesce(ended_at, +∞)`; không có → `422 TRAP_SESSION_NOT_FOUND`.
   Ảnh trùng `(trap_session_id, sha256)`: kết quả `PENDING` → trả lại kết quả đó với `200`; đã xác minh
   hoặc `REJECTED` → `409 IMAGE_ALREADY_PROCESSED`.
4. **Lưu ảnh gốc** vào MinIO (`put_bytes`, content type đã kiểm tra). Lỗi → `503 STORAGE_*`; không
   có gì để bồi hoàn.
5. **Inference** `engine.predict(validated)` — chạy ngoài event loop, có giới hạn đồng thời và timeout
   (BE-04). Lỗi → xóa ảnh gốc (best-effort) và trả lỗi của engine (`503 INFERENCE_BUSY`,
   `503 INFERENCE_TIMEOUT`, `500 INFERENCE_FAILED`, `500 INFERENCE_INVALID_OUTPUT`, `503
   MODEL_NOT_READY`). 0 detection là kết quả hợp lệ.
6. **Ảnh annotated** (`render_annotations`) → MinIO. Lỗi render/upload chỉ log `WARNING` và tiếp tục
   với `annotated_* = NULL`: frontend vẽ box từ tọa độ nên không phụ thuộc ảnh này.
7. **Ghi database (tx1, một transaction):** khóa dòng trạm (`FOR UPDATE`), tìm lại phiên bẫy chứa
   `capturedAt` — khác phiên ở bước 3 (phiên vừa được thay trong lúc inference) → bồi hoàn object,
   `409 TRAP_SESSION_CONFLICT`; ghi `trap_images`, `detections` (`PENDING`, snapshot model),
   `detection_boxes` (`source = MODEL`), `activities` (DETECTION). **Không** cập nhật
   `stations.last_sync_at`/`sync_status` (D02: upload thủ công không phải đồng bộ thiết bị). Race
   trùng ảnh (`uq_trap_images_trap_session_id_sha256`) → bồi hoàn object và trả bản ghi thắng như
   bước 3. Mọi lỗi/hủy request sau khi đã lưu object → bồi hoàn được `asyncio.shield`; xóa thất bại
   → log `ERROR` "Orphan object requires cleanup" kèm bucket/key.
8. **Response `201`** `AnalyzeImageResult { image, detection }` với URL ngắn hạn (§6).

Không tuyên bố PostgreSQL và MinIO có distributed transaction: thứ tự "object trước, DB sau" + bồi
hoàn đảm bảo **không bao giờ có bản ghi DB trỏ tới object không tồn tại**; trường hợp xấu nhất là
object mồ côi (không có dòng DB) — xem §4.

## 4. Failure handling

| Tình huống | Kết quả cho client | Dữ liệu | Bồi hoàn |
|---|---|---|---|
| Validation ảnh thất bại | 413 / 415 / 422 | Không ghi gì | — |
| Không có phiên bẫy chứa `capturedAt` | 422 `TRAP_SESSION_NOT_FOUND` | Không ghi gì | — |
| Upload ảnh gốc lên MinIO thất bại | 503 `STORAGE_UNAVAILABLE` / `STORAGE_TIMEOUT` | Không ghi gì | — |
| Inference thất bại / bận / timeout / model chưa sẵn sàng | 500 / 503 (+`Retry-After`) | Không ghi DB | Xóa ảnh gốc (best-effort) |
| Render/upload annotated thất bại | 201 bình thường, `annotatedImageRef = null` | Lưu đủ, `annotated_* = NULL` | Xóa annotated nếu đã lên một phần |
| Transaction DB thất bại | 500 (hoặc 503 nếu DB không truy cập được) | Rollback toàn bộ | Xóa ảnh gốc + annotated (best-effort) |
| Hai request cùng ảnh cùng phiên bẫy (race) | Request thua nhận kết quả của request thắng (200) hoặc 409 | Một bộ bản ghi | Request thua xóa object của mình |
| Client retry sau timeout mạng | 200 với kết quả đã tạo (idempotent theo SHA-256) | Không trùng | — |
| Xóa object khi bồi hoàn thất bại | Không đổi mã lỗi đã trả | Object mồ côi, không có dòng DB | Log `ERROR` kèm bucket + object key + request ID (không secrets) |
| Request bị hủy (client ngắt kết nối) | — | Như "DB thất bại" nếu chưa commit | Bồi hoàn trong `except BaseException`/`finally`; inference đang chạy vẫn chạy hết (BE-04) |
| Process chết giữa MinIO put và commit | — | Object mồ côi | Dọn bằng đối soát (prefix ↔ DB) — DEFERRED |
| Bản nháp bị bỏ dở (không confirm/discard) | — | Còn `PENDING`, hiển thị là "chờ xác minh" (không phải quan sát) | Người dùng bỏ thủ công (discard); không có job dọn tự động (OD-11) |
| Phiên bẫy của trạm bị thay trong lúc inference (BE-07) | 409 `TRAP_SESSION_CONFLICT` | Không ghi gì | Xóa ảnh gốc + annotated |

Kiểm chứng BE-07 (PostgreSQL + MinIO thật, detector giả chỉ để tiêm lỗi — `tests/integration/test_detection_faults_real.py`):
upload ảnh gốc lỗi, inference lỗi, inference timeout, annotated lỗi, DB lỗi, bồi hoàn lỗi (log orphan), hủy request, đổi phiên trong lúc inference, hai analyze trùng đồng thời, confirm ↔ discard đồng thời, hai confirm khác nhau đồng thời — PASS.

Mọi lỗi 5xx log traceback phía server; response chỉ có thông điệp an toàn (RESPONSE_STANDARD). Không
lưu stack trace hay đường dẫn nội bộ vào database.

## 5. Object keys

Dùng `generate_object_key(category, ext)` hiện có: `<category>/<yyyy>/<mm>/<uuid4hex>.<ext>`.

| Đối tượng | Bucket | Key | Ghi chú |
|---|---|---|---|
| Ảnh bẫy gốc | `MINIO_BUCKET_ORIGINALS` | `trap-images/2026/12/3f2a….jpg` | `ext` theo định dạng đã sniff (`jpg`/`png`) |
| Ảnh annotated | `MINIO_BUCKET_DETECTIONS` | `annotated/2026/12/9c1b….jpg` | Luôn JPEG |
| Ảnh đính kèm cảnh báo/nhật ký | `MINIO_BUCKET_ORIGINALS` | `attachments/2026/12/….jpg` | IMPLEMENTED BE-08 (OD-06/D06); key lưu ở `attachments.object_key`; đọc qua IMG-01 (phạm vi token `a`) |
| Tệp báo cáo | `MINIO_BUCKET_REPORTS` | `reports/<reportId>/<code>.csv` | IMPLEMENTED BE-08 (D07); key **suy ra** từ `reports.id`/`code` (không thêm cột, không migration) vì tệp được ghi sau khi có id; chỉ tải qua RPT-06 (cần đăng nhập), không bao giờ qua IMG-01 |

So với cấu trúc đề xuất `farms/{farm_id}/stations/{station_id}/…`: không dùng vì trạm có thể đổi lô/vườn
(frontend cho sửa) làm key "nói dối", và key phải sinh trước khi có `id` từ DB. Quan hệ đã có trong
database; key chỉ cần duy nhất và không đoán được.

## 6. Image access contract

Frontend hiển thị ảnh bằng thẻ `<img src>` và **không** gửi được header `Authorization` cho thẻ này.

| Phương án | Ưu | Nhược |
|---|---|---|
| **A. Presigned GET URL** (ADR-015, đã kiểm chứng BE-03) | Không cần code proxy; MinIO phục vụ trực tiếp; URL hết hạn; bucket vẫn private | Trình duyệt phải truy cập được `MINIO_PUBLIC_ENDPOINT` (HTTPS khi demo public — cần endpoint public thứ hai ở BE-10); ký cho đúng host, không thay host sau khi ký |
| **B. Backend proxy** `GET /api/v1/images/{token}` (token ký HMAC ngắn hạn trong URL) | Chỉ một endpoint public (backend); MinIO không cần lộ ra | Thêm code; ảnh đi qua backend (một worker) |

**Contract (độc lập phương án):** các trường `imageRef`, `annotatedImageRef`, `url` (attachment) là
**URL tuyệt đối, ngắn hạn, không cần header**, sinh khi trả response, hết hạn sau
`IMAGE_URL_TTL_SECONDS` (mặc định 900 s, 60–3600). Frontend coi chúng là chuỗi opaque (giống hiện
nay) và lấy lại bằng cách query lại API khi hết hạn. Database không lưu URL.

**Quyết định PO (OD-10, BE-06 prompt; D03, BE-07):** phương án **B** — proxy backend với token ký
ngắn hạn, **IMPLEMENTED ở BE-07**; MinIO không expose.

Triển khai (BE-07): URL = `PUBLIC_BASE_URL + /api/v1/images/<token>`; token =
`v1.<base64url(scope|exp|key)>.<base64url(HMAC-SHA256(IMAGE_URL_SECRET, "agriguard-image-v1." +
payload))>`; scope `o` (bucket ảnh gốc, tiền tố `trap-images/`, `samples/`) hoặc `d` (bucket
detections, tiền tố `annotated/`); chỉ key `.jpg`/`.png`; token ≤ 800 ký tự. Kiểm tra chữ ký trước,
rồi hạn dùng → 403 `IMAGE_TOKEN_INVALID`/`IMAGE_TOKEN_EXPIRED`; object thiếu → 404. Response stream
từ MinIO (`Cache-Control: private, max-age=<thời gian còn lại>`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`). `IMAGE_URL_SECRET` bắt buộc khi bật demo auth: ≥ 32 ký tự ngẫu
nhiên, khác mật khẩu DB/MinIO/demo; không log. Path chứa token được che (`<redacted>`) trong log.
Production yêu cầu `PUBLIC_BASE_URL` https. Presigned GET (A, ADR-015) vẫn là năng lực của adapter nhưng
không dùng cho trình duyệt. Không bao giờ giả định trình duyệt truy cập được hostname nội bộ
(`minio:9000`).

## 7. Confirm và discard

**Confirm** `POST /detections/{id}/confirm` (DET-03), một transaction:

1. `detectionId` phải khớp path và `imageId` phải là ảnh của detection (422 `DETECTION_MISMATCH`).
   `SELECT … FOR UPDATE` detection; không tồn tại → 404; không còn `PENDING`: gửi lại **y hệt** quyết
   định đã lưu → `200` với `unchanged: true` (không ghi gì); khác → `409 DETECTION_ALREADY_CONFIRMED`.
2. Áp dụng `boxes` từ client: box `MODEL` (có `id`) chỉ được đổi `rejected`; box không có `id` là box
   `MANUAL` mới (tọa độ chuẩn hóa trong ảnh, `confidence = null`, nhãn là lớp mục tiêu) — sai → 422
   `INVALID_BOUNDING_BOX`.
3. Backend suy ra trạng thái: có box `MODEL` bị loại hoặc có box thủ công → `ADJUSTED`, ngược lại
   `VERIFIED`; client gửi khác → 422 `VERIFICATION_MISMATCH`. `REJECTED` bỏ qua box. Ghi
   `verified_by`, `verified_at`, `note`; `verified_count` = số box không `rejected` (`REJECTED`:
   `NULL`).
4. Ghi `activities`. Từ BE-08: với `VERIFIED`/`ADJUSTED`, chạy alert engine (§9.2) **trong cùng
   transaction** — cảnh báo, sự kiện, thông báo, activity commit hoặc rollback cùng xác nhận (BE-07
   không có bước này — D09).
5. Response `SaveDetectionResult { record, detection, alert, unchanged }` — `alert` là cảnh báo vừa
   tạo/nâng mức hoặc `null`. Với `REJECTED`, `record` và `alert` là `null` (frontend mock trả
   placeholder — ADAPT).

**Discard** `DELETE /detections/{id}` (DET-04): chỉ khi `PENDING`; xóa detection (boxes CASCADE) và
ảnh, ghi `activities` trong một transaction, sau commit xóa object gốc + annotated của chính bản nháp
(best-effort, lỗi → log "Orphan object requires cleanup after discard"); ảnh mẫu `samples/` không
bao giờ bị xóa. Confirm và discard đồng thời: đúng một bên thắng (khóa dòng). Không còn `PENDING` → 409
(frontend mock im lặng bỏ qua — ADAPT: frontend đã nuốt lỗi khi discard).

## 8. Counting semantics

Ba đại lượng **khác nhau**, không được trộn lẫn:

| # | Đại lượng | Định nghĩa | Nguồn |
|---|---|---|---|
| 1 | **Model count** (`rawCount`) | Số object class `ray_chong_canh` model phát hiện trên **một ảnh** | `detections.model_pest_count` |
| 2 | **Trap count** (`trapCount`) | Số rầy đang có trên tấm bẫy tại thời điểm chụp, **do người xác minh** | `verified_count` của một quan sát (`VERIFIED`/`ADJUSTED`) |
| 3 | **New count** (`newCount`) | **Ước lượng** số rầy mới giữa hai lần chụp liên tiếp của **cùng phiên bẫy** | `trap_count − trap_count_trước`; quan sát đầu tiên của phiên = `trap_count` (bẫy mới bắt đầu từ 0); giảm → `NULL` (không xác định) |

**Quan sát (observation)** = một detection có `verification_status IN ('VERIFIED', 'ADJUSTED')`
(`OBSERVATION_STATUSES`, `src/modules/common.py`). `PENDING` là bản nháp AI chưa xác minh: không phải
quan sát, chỉ đếm riêng (`pendingRecords`), không vào trend/tổng/số hiện tại; `REJECTED` không bao
giờ là quan sát. Thứ tự trong phiên: `(captured_at, trap_image id)`; `newCount` tính trên **toàn bộ**
quan sát của phiên trước khi áp bộ lọc (bộ lọc ngày không làm đổi baseline).

Lý do new count chỉ là ước lượng: rầy có thể rơi/bị che, côn trùng khác bị nhận nhầm, ảnh khác góc.
Tài liệu và UI phải gọi là "số rầy mới ghi nhận (ước lượng)".

SQL tham chiếu (BE-07, `src/modules/monitoring/repository.py`; kiểm chứng REAL trong
`tests/integration/test_detection_api_real.py::test_monitoring_semantics_from_persisted_observations`):

```sql
SELECT d.id,
       d.verified_count AS trap_count,
       CASE
         WHEN prev IS NULL THEN d.verified_count
         WHEN d.verified_count >= prev THEN d.verified_count - prev
       END AS new_count
FROM (
  SELECT d.*, LAG(d.verified_count) OVER (
           PARTITION BY i.trap_session_id ORDER BY i.captured_at, i.id) AS prev
  FROM detections d JOIN trap_images i ON i.id = d.trap_image_id
  WHERE d.verification_status IN ('VERIFIED', 'ADJUSTED')
) AS d;
```

### 8.1. Công thức thống kê (dashboard, monitoring, báo cáo)

| Chỉ số (frontend) | Công thức |
|---|---|
| `StationSnapshot.latestCount` | Trap count của quan sát mới nhất (theo `captured_at`) **trong phiên `ACTIVE`** của trạm; trạm chưa có quan sát → **không có dữ liệu** (`stationsWithData`, `hasCurrentData`, trend `null`), khác với quan sát bằng 0 |
| `StationSnapshot.riskLevel` | `levelForCount(latestCount, thresholds)`: mức cao nhất có `min_count <= latestCount` |
| `DashboardMetrics.latestTotalCount`, `MonitoringStats.currentTrapTotal`, `FarmSummary.latestTotalCount` | Tổng `latestCount` của các trạm trong phạm vi (mỗi trạm một giá trị, không cộng ảnh) |
| `DashboardMetrics.syncedRecentlyCount` | Số trạm có `last_sync_at >= now − 24h` (luôn 0 trong demo: không đồng bộ thiết bị — D02) |
| `DashboardMetrics.stationsWithData` (mới, BE-07) | Số trạm trong phạm vi có ít nhất một quan sát trong phiên `ACTIVE` |
| `DashboardMetrics.openAlerts` / `newAlerts` / `stationsWithAlert` | Cảnh báo `status <> RESOLVED` / `= NEW` / số trạm distinct có cảnh báo mở |
| `MonitoringStats.totalRecords`, `verifiedRecords`, `pendingRecords` | Số quan sát (`VERIFIED+ADJUSTED`) trong khoảng (hai giá trị bằng nhau); số bản nháp `PENDING` trong phạm vi, đếm riêng |
| `MonitoringStats.newInRange`, `PlotComparisonItem.newInRange` | Tổng `new_count` (bỏ `NULL`) của quan sát có `captured_at` trong khoảng |
| `MonitoringStats.sessionTotal` | Tổng theo phiên của **max trap count trong khoảng** của từng phiên |
| `TrapSessionSummary.finalCount`, `peakLevel` | Max trap count của phiên; mức tương ứng |
| Trend `metric=trap` | Mỗi trạm × kỳ (ngày/tuần/tháng, theo lịch Asia/Ho_Chi_Minh): **max** trap count trong kỳ; kỳ không có ảnh → `null` |
| Trend `metric=new` | Mỗi trạm × kỳ: tổng `new_count` đã biết (bỏ `NULL`); kỳ không có quan sát → `null` |
| `PlotComparisonItem.currentCount`, `peakCount` | Tổng `latestCount` các trạm của lô; max trap count trong khoảng |
| `MonitoringRecord.riskLevel` | Tính khi đọc theo ngưỡng **hiện hành** (đổi ngưỡng → mức hiển thị đổi; cảnh báo đã phát sinh giữ snapshot) |

Không bao giờ: cộng trap count của nhiều ảnh cùng phiên; coi chênh lệch giữa hai ảnh là số rầy mới
chính xác; cộng dồn qua các phiên khác nhau như một bẫy.

## 9. Alert workflow

> **Đính chính tại BE-08 (prompt BE-08, D04 — ưu tiên hơn bản PLANNED BE-05):** bản trước tạo
> **cảnh báo mới** mỗi lần mức tăng trong một phiên bẫy (theo `evaluateAlertRule` của mock). BE-08
> dùng mô hình **episode**: tối đa một cảnh báo mở mỗi trạm; mức tăng **cập nhật tại chỗ** cảnh báo
> đang mở (sự kiện `UPDATED`) thay vì tạo cảnh báo mới. Ảnh đến muộn không phát sinh cảnh báo. Thiếu
> ngưỡng là lỗi rõ ràng (503), không im lặng trả `NORMAL`.

### 9.1. Mức và ngưỡng

- Mức (**3 mức** từ 27/12/2026, quyết định PO): `NORMAL` (Bình thường), `WATCH` (Cần theo dõi),
  `CRITICAL` (Cảnh báo cao). `WARNING` (Cảnh báo) không còn được cấu hình hay phát sinh; giá trị này
  vẫn hợp lệ trong DB để cảnh báo/thông báo cũ hiển thị đúng (không migration). Dòng `WARNING` còn sót
  trong `alert_thresholds` (DB seed trước thay đổi) bị bỏ qua khi đọc và bị xóa ở lần lưu ngưỡng kế
  tiếp; `minAlertLevel = WARNING` còn sót được đổi thành `CRITICAL` khi lưu ngưỡng.
- Ngưỡng là **cấu hình** trong `alert_thresholds` (một dòng/mức), đọc từ PostgreSQL mỗi lần đánh giá,
  sửa qua `PUT /settings/thresholds` (chỉ ADMIN, D02). Không hardcode trong code hay migration.
- Hợp lệ khi: đúng 3 mức `NORMAL`/`WATCH`/`CRITICAL`, không trùng, không âm, `NORMAL = 0`, tăng nghiêm ngặt theo thứ tự mức. Cấu
  hình thiếu/không hợp lệ (hoặc thiếu `app_settings`) → xác nhận trả 503 `THRESHOLDS_NOT_CONFIGURED`
  / `SETTINGS_NOT_CONFIGURED` và rollback toàn bộ (detection vẫn `PENDING`) — **không** fallback về
  giá trị mặc định.
- Giá trị khởi tạo cho demo: `0 / 5 / 7` con/bẫy (3 mức, theo patch frontend của PO 27/12/2026;
  trước đó `0 / 3 / 5 / 7`) với nhãn **DEMO_DEFAULT**
  (OD-05, D03 BE-08), tạo bởi lệnh seed tường minh `scripts.seed_demo` (BE-06), mô tả mỗi mức có chú
  thích "[DEMO_DEFAULT — giá trị demo, chưa được chuyên gia xác nhận]". Không tuyên bố ngưỡng đã được
  kiểm chứng khoa học; báo cáo và `/settings` mang cờ/disclaimer DEMO_DEFAULT.
- Nội dung cảnh báo (cùng câu chữ `alertTitle`/`alertMessage` của frontend) chỉ khuyến nghị
  **kiểm tra/xác minh/tham vấn cán bộ BVTV**; không chỉ định thuốc, liều lượng hay biện pháp phun.

### 9.2. Alert engine (BE-08, chạy trong transaction của `POST /detections/{id}/confirm`)

Đầu vào: một detection vừa chuyển sang `VERIFIED`/`ADJUSTED`. `PENDING` và `REJECTED` **không bao
giờ** phát sinh hay cập nhật cảnh báo (D04). Số đếm = `verified_count` của **một** ảnh (không cộng
dồn các ảnh trong phiên, không tracking).

1. Khóa hàng `stations` `FOR UPDATE` → mọi đánh giá của một trạm chạy tuần tự (hai xác nhận đồng thời
   không thể tạo hai cảnh báo).
2. Chỉ trạng thái **hiện tại** được đánh giá: ảnh phải thuộc phiên bẫy `ACTIVE` của trạm và là quan
   sát mới nhất của trạm (`captured_at`, rồi id ảnh). **Ảnh đến muộn** (cũ hơn quan sát mới nhất) hoặc
   thuộc phiên đã đóng: vẫn là quan sát hợp lệ cho monitoring/báo cáo nhưng không tạo/nâng cảnh báo.
3. `level` = mức cao nhất có `minCount ≤ verified_count`. `NORMAL` hoặc thấp hơn
   `app_settings.min_alert_level` → không có cảnh báo.
4. Episode — tối đa **một cảnh báo mở** (chưa `RESOLVED`) mỗi trạm:
   - chưa có cảnh báo mở → **tạo** (`status = NEW`, mã `CB-<năm giờ VN>-<id 4 chữ số>`, snapshot
     `level`, `pest_count`, `threshold_min_count`, `threshold_label`, `title`, `message`,
     `detection_id`, `trap_session_id`; sự kiện `CREATED` với actor hệ thống);
   - có cảnh báo mở và `level` **cao hơn** → **nâng mức tại chỗ** (cập nhật mức, số đếm, snapshot
     ngưỡng, tiêu đề/nội dung, bằng chứng `detection_id`; sự kiện `UPDATED`);
   - có cảnh báo mở và `level` bằng hoặc thấp hơn → không thay đổi (kể cả `CRITICAL` với số đếm lớn
     hơn: số đếm mới xem ở monitoring).
5. **Không tự đóng**: số đếm giảm, thay tấm bẫy hay đổi ngưỡng đều không đóng cảnh báo; chỉ người
   dùng đóng (`RESOLVED` + ghi chú). Sau khi đóng, quan sát vượt ngưỡng tiếp theo mở episode mới.
6. Tạo/nâng mức → activity `ALERT` (hệ thống) và — khi `notify_in_app` bật — một thông báo `ALERT`
   (link `/alerts/{id}`).
7. Chống trùng khi retry: gửi lại y hệt → `unchanged: true`, engine không chạy lại, trả lại cảnh báo
   đã gắn với detection; `UNIQUE (alerts.detection_id)` + quy tắc episode chặn trùng ở mức database.

Cảnh báo lưu snapshot tại thời điểm phát sinh/nâng mức: đổi ngưỡng sau đó **không** phân loại lại
cảnh báo (mức rủi ro của quan sát hiển thị ở monitoring vẫn tính theo ngưỡng hiện hành khi đọc).

**Dữ liệu dev có sẵn (D08):** hai detection `VERIFIED` tạo ở BE-07 (trước khi có alert engine) **không**
được tự động sinh cảnh báo lịch sử; BE-08 không chạy đối soát. Nếu PO cần, đối soát phải là lệnh
tường minh, idempotent, có dry-run, không chạy trên dev khi chưa được yêu cầu.

### 9.3. Vòng đời

```mermaid
stateDiagram-v2
    [*] --> NEW: tạo tự động (actor = hệ thống)
    NEW --> ACKNOWLEDGED: acknowledge
    NEW --> IN_PROGRESS: status
    NEW --> RESOLVED: status + note
    ACKNOWLEDGED --> IN_PROGRESS: status
    ACKNOWLEDGED --> RESOLVED: status + note
    IN_PROGRESS --> RESOLVED: status + note
    RESOLVED --> IN_PROGRESS: mở lại
```

| Hành động | Endpoint | Quyền | Ghi chú | `alert_events.action` |
|---|---|---|---|---|
| Tiếp nhận | `POST /alerts/{id}/acknowledge` | `alert:manage` | Chỉ từ `NEW`; đặt `acknowledged_at`; nếu chưa có người phụ trách → actor | `ACKNOWLEDGED` |
| Đổi trạng thái | `POST /alerts/{id}/status` | `alert:manage` | Chỉ tiến theo `NEW → ACKNOWLEDGED → IN_PROGRESS → RESOLVED`; trùng trạng thái → 422; `RESOLVED` cần `note` (→ `resolution_note`, `resolved_at`); mở lại `RESOLVED → IN_PROGRESS` xóa `resolved_at`/`resolution_note` | `STATUS_CHANGED` |
| Giao người | `POST /alerts/{id}/assign` | `alert:assign` | `userId` phải là demo account đang hoạt động | `ASSIGNED` |
| Ghi chú | `POST /alerts/{id}/notes` | `alert:manage` | Không rỗng | `NOTE` |
| Đính kèm | `POST /alerts/{id}/attachments` | `alert:manage` | Multipart; tối đa 6 ảnh/cảnh báo | `ATTACHMENT` |
| Liên kết nhật ký | (khi tạo/sửa nhật ký có `alertId`) | `journal:write` | — | `JOURNAL_LINKED` |

Mỗi thay đổi cập nhật `alerts.updated_at`, thêm một `alert_events` (actor = demo account lấy từ phiên
đăng nhập) và một `activities`. Mở lại `RESOLVED → IN_PROGRESS` bị từ chối (422
`INVALID_STATUS_TRANSITION`) khi trạm đã có cảnh báo mở khác. Giao việc và đóng cảnh báo tạo thông
báo; thao tác trên cảnh báo đánh dấu đã đọc thông báo của cảnh báo đó cho người thao tác. Cảnh báo
không bị xóa. Ảnh đính kèm: bucket private `MINIO_BUCKET_ORIGINALS`, key
`attachments/YYYY/MM/<uuid>.<ext>` do backend sinh; upload trước, ghi DB sau; DB lỗi → xóa object
(best-effort, log key) — PostgreSQL và MinIO **không** có transaction chung.

## 10. Quan sát lịch sử DEMO (BE-10A.1)

### 10.1. Vấn đề và cấu hình

Trước BE-10A.1, `capturedAt` phải nằm trong một phiên bẫy có sẵn của trạm. Trạm được tạo hôm nay chỉ có
phiên bắt đầu hôm nay, nên mọi ngày trong quá khứ bị từ chối (422 `TRAP_SESSION_NOT_FOUND`) **trước**
khi lưu ảnh hay chạy YOLO. Ngoài ra unique `(trap_session_id, sha256)` chặn dùng lại cùng ảnh.

Cấu hình `DEMO_HISTORICAL_OBSERVATIONS_ENABLED` (Pydantic Settings, mặc định `false`):

- Cho phép ở `APP_ENV` = `development`, `test`, `demo`; **bị từ chối khi khởi động** nếu `APP_ENV=production`.
- Đọc qua `GET /settings` (`demoHistoricalObservations`, chỉ đọc) để frontend hiển thị nhãn "Chế độ DEMO";
  frontend không tự quyết định — backend luôn kiểm tra lại.
- Docker Compose truyền `${DEMO_HISTORICAL_OBSERVATIONS_ENABLED:-false}`; đổi cờ cần khởi động lại backend.

### 10.2. Ngữ nghĩa thời điểm

| Request | Chế độ | `capturedAt` lưu | `capturedAtSource` | Định danh trùng |
|---|---|---|---|---|
| Không gửi `capturedAt` | cả hai | giờ backend nhận | `UPLOAD_TIME` | `(trapSessionId, sha256)` |
| Gửi `capturedAt` | thường | giá trị gửi | `CLIENT` | `(trapSessionId, sha256)` |
| Gửi `capturedAt` | DEMO | giá trị gửi = **thời điểm quan sát do người dùng chọn** | `DEMO_OBSERVATION` | `(stationId, capturedAt, sha256)` |

`uploadedAt` luôn là giờ backend nhận. Monitoring, trend, dashboard, báo cáo dùng `capturedAt` (không dùng
`uploadedAt`). Backend không đọc tên tệp hay EXIF để thay thời điểm người dùng chọn. Frontend gửi ISO 8601 có
offset; ô nhập được hiểu là **giờ Việt Nam (+07:00)** bất kể múi giờ trình duyệt.

### 10.3. Xác định phiên bẫy (chế độ DEMO, có `capturedAt`)

Thực hiện dưới khóa hàng trạm (`SELECT … FOR UPDATE`), trong **cùng transaction** với việc ghi ảnh/detection:

- **A — đã có phiên chứa thời điểm** (`started_at ≤ t < ended_at`, hoặc phiên ACTIVE với `t ≥ started_at`):
  dùng phiên đó (kể cả phiên `FIELD`). Không tạo phiên mới.
- **B — khoảng trống trong quá khứ:** tạo phiên `origin = DEMO_HISTORICAL`, `status = CLOSED`, khoảng
  `[max(00:00 ngày địa phương của t, ended_at phiên trước), min(00:00 ngày kế tiếp, started_at phiên sau))`.
  Ngày theo Asia/Ho_Chi_Minh. Hệ quả: **tối đa một phiên DEMO mỗi trạm mỗi ngày**, không bao giờ chồng lấn
  phiên khác (CHECK + kiểm tra khoảng), quan sát cùng ngày được gộp vào cùng phiên DEMO. Mã
  `TS-<mã trạm>-<YYYYMMDD>-DEMO` (thêm `-2`, `-3`… khi trùng), `trap_type` rỗng, ghi chú "Phiên lịch sử DEMO
  tạo tự động … Không phải phiên bẫy được ghi nhận tại vườn."
- **C — đuôi mở:** khoảng tính được kéo dài tới sau thời điểm hiện tại (hôm nay, sau phiên cuối, trạm không
  có phiên ACTIVE) → 422 `TRAP_SESSION_NOT_FOUND`. Backend không tạo phiên "đang diễn ra" giả; người dùng
  bắt đầu phiên bẫy thật (TRAP-01).
- **D — cờ tắt:** giữ quy tắc nghiêm ngặt; thông điệp lỗi kèm gợi ý "Chế độ quan sát lịch sử DEMO đang tắt
  trên máy chủ."

Lý do chọn gộp theo ngày (quyết định kỹ thuật, PO chưa quy định): mỗi ngày quan sát là một "tấm bẫy" độc lập
→ `newCount` của quan sát đầu ngày = baseline, không suy ra chênh lệch giữa các ngày không có tấm bẫy thật
liên tục; số phiên tạo ra có giới hạn; không cần người dùng tạo phiên thủ công.

Nếu ảnh/inference/DB lỗi sau khi đã tính phiên, transaction rollback nên phiên DEMO **không** còn lại;
object MinIO đã ghi được xóa best-effort (§4).

### 10.4. Trùng ảnh

- DEMO + có `capturedAt`: cùng trạm + cùng thời điểm + cùng SHA-256 → bản nháp `PENDING` trả lại (200,
  `duplicate: true`) hoặc 409 `IMAGE_ALREADY_PROCESSED`. Cùng ảnh ở thời điểm/ngày khác → quan sát mới (YOLO
  chạy lại, ảnh lưu thành object mới).
- Bảo vệ bằng unique index một phần `uq_trap_images_demo_observation` trong PostgreSQL; request đồng thời
  (double-click) → request thua nhận `IntegrityError` theo tên ràng buộc, trả bản thắng như trùng và xóa
  object của mình. Không chỉ dựa vào SELECT rồi INSERT.
- Không gửi `capturedAt` (cả hai chế độ): giữ định danh `(trapSessionId, sha256)` — double-click khi để trống
  thời điểm vẫn là trùng.

### 10.5. Monitoring, cảnh báo, báo cáo

- Monitoring/trend/dashboard: quan sát DEMO là quan sát bình thường sau khi `VERIFIED`/`ADJUSTED`, đặt đúng
  ngày `capturedAt`; `MonitoringRecord.capturedAtSource = DEMO_OBSERVATION` để giao diện gắn nhãn DEMO.
  `newCount` tính trong phiên (§8) nên mỗi ngày DEMO bắt đầu bằng baseline.
- Số hiện tại của trạm vẫn là quan sát mới nhất trong phiên `ACTIVE`; quan sát quá khứ không đổi
  `hasCurrentData`, nhưng có thể là `latestRecord` theo `capturedAt`.
- Cảnh báo: alert engine (§9.2) chỉ đánh giá quan sát mới nhất của phiên ACTIVE — phiên DEMO luôn CLOSED nên
  quan sát lịch sử **không** sinh cảnh báo hay thông báo (giữ D08 BE-08: ảnh đến muộn không cảnh báo).
- Báo cáo: khi kỳ có quan sát `DEMO_OBSERVATION`, phần lưu ý (preview và CSV) thêm "Kỳ báo cáo có N quan sát
  lịch sử DEMO …"; cột phiên hiển thị mã `-DEMO`.
- Hoàn tác phiên bẫy (TRAP/journal revert) không mở lại phiên DEMO; thời điểm kết thúc phiên trước chỉ xét
  phiên `FIELD`.

### 10.6. Giới hạn

- Chế độ thường không đổi: muốn quan sát ngày cũ phải có phiên bẫy thật chứa ngày đó.
- Không tạo dữ liệu thiết bị giả; `syncedAt` vẫn `null`; nhãn "DEMO" là bắt buộc trên giao diện.
- Không có lệnh seed hàng loạt dữ liệu lịch sử; mỗi quan sát là một thao tác người dùng có inference thật.
