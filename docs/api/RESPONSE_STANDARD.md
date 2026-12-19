# API Response Standard — AgriGuard AI Backend

Trạng thái: **IMPLEMENTED & VERIFIED tại BE-03** cho endpoint nền tảng; quy ước được PO **chấp thuận tại BE-03.1 (D02 / AUD-047, [ADR-030](../architecture/ADR.md))**. Đối chiếu từng endpoint nghiệp vụ với frontend: BE-05.

Nguồn đối chiếu frontend (read-only, BE-03): `bc15102_fe/src/services/api/httpClient.ts`, các TypeScript interfaces trong `src/types`, `docs/API_CONTRACTS.md` của frontend.

## 1. Nguyên tắc

| Chủ đề | Quy định | Lý do (frontend) |
|---|---|---|
| Success body | Trả **trực tiếp** resource/typed schema, không bọc `{success, data}` | `httpClient` trả nguyên body làm `T` |
| JSON naming | **camelCase** (`ApiSchema`: alias camelCase, input nhận cả snake_case) | Interfaces TypeScript dùng camelCase |
| Danh sách | Mảng JSON thuần | Frontend phân trang phía client (`usePagination`) |
| Xóa | `204 No Content` | `httpClient` xử lý 204 |
| Thời gian | ISO-8601 **có offset** (UTC `Z`/`+00:00` hoặc `+07:00`); ngày thuần `YYYY-MM-DD` | Ví dụ frontend dùng `+07:00` |
| Enum | Chuỗi UPPER_CASE | Kiểu union của frontend |
| Query filter | camelCase; mảng = lặp key; giá trị `ALL` không gửi | Cách frontend dựng query |
| Request ID | Header `X-Request-ID` ở mọi response (expose qua CORS) | Đối chiếu log |

## 2. Error body

```json
{
  "success": false,
  "detail": "Dữ liệu gửi lên không hợp lệ.",
  "errors": {"farmId": "Field required"},
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Dữ liệu gửi lên không hợp lệ.",
    "details": [{"field": "farmId", "location": "body", "code": "MISSING", "message": "Field required"}],
    "request_id": "6f1c..."
  },
  "meta": {"request_id": "6f1c...", "timestamp": "2026-12-18T15:51:44.497833+00:00"}
}
```

- `detail` (string) và `errors` (map field → message) là hai trường frontend đọc (`body.detail`, `body.errors`). `errors` chỉ xuất hiện khi có lỗi theo field.
- `error` + `meta` giữ nguyên envelope đã có trước BE-03 (tương thích ngược, dùng cho log/hỗ trợ).
- Không bao giờ chứa: stack trace, SQL, input thô (mật khẩu), endpoint/credential nội bộ, thông điệp SDK.

## 3. Status code và error code

| Status | Error code mặc định | Khi nào | Header giữ lại |
|---|---|---|---|
| 400 | `BAD_REQUEST` | Yêu cầu sai cú pháp/khóa object không hợp lệ | — |
| 401 | `AUTHENTICATION_REQUIRED` | Thiếu/sai token | `WWW-Authenticate: Bearer` |
| 403 | `PERMISSION_DENIED` | Không đủ quyền | — |
| 404 | `RESOURCE_NOT_FOUND`, `STORAGE_OBJECT_NOT_FOUND` | Không tìm thấy | — |
| 405 | `METHOD_NOT_ALLOWED` | Sai method | `Allow` |
| 409 | `CONFLICT` | Xung đột trạng thái — **chỉ khi service quyết định** (không tự map mọi `IntegrityError`) | — |
| 413 | `IMAGE_TOO_LARGE` | Ảnh vượt dung lượng/kích thước/số pixel (BE-04) | — |
| 415 | `UNSUPPORTED_IMAGE_FORMAT` | Ảnh không phải JPEG/PNG (theo nội dung) (BE-04) | — |
| 422 | `VALIDATION_ERROR`, `BUSINESS_RULE_VIOLATION`, `INVALID_IMAGE` | Request validation (kể cả JSON hỏng) / quy tắc nghiệp vụ / ảnh rỗng-hỏng | — |
| 500 | `INTERNAL_SERVER_ERROR`, `STORAGE_ERROR`, `MODEL_NOT_FOUND`, `MODEL_INTEGRITY_ERROR`, `MODEL_LOAD_FAILED`, `UNSUPPORTED_DEVICE`, `INFERENCE_FAILED`, `INFERENCE_INVALID_OUTPUT` | Lỗi không lường trước; storage sai quyền/thiếu bucket/cấu hình; model/inference lỗi | — |
| 503 | `SERVICE_UNAVAILABLE`, `DATABASE_UNAVAILABLE`, `STORAGE_UNAVAILABLE`, `STORAGE_TIMEOUT`, `MODEL_NOT_READY`, `INFERENCE_BUSY`, `INFERENCE_TIMEOUT`, `INFERENCE_ENGINE_CLOSED` | Dependency tạm thời không khả dụng | `Retry-After` (trừ `INFERENCE_ENGINE_CLOSED`) |

Error code ảnh/inference (BE-04) đã có trong `ErrorCode` nhưng chưa có endpoint dùng (BE-07). Chi tiết: [docs/ai/INFERENCE_ENGINE.md](../ai/INFERENCE_ENGINE.md).

Frontend ánh xạ 400/422 → VALIDATION, 401, 403, 404, 409, 501 (status → mã nội bộ của frontend); `error.code` của backend chi tiết hơn và ổn định.

## 4. Health endpoints (ngoài `/api/v1`)

- `GET /health/live` → `200 {"status": "alive"}` (không chạm dependency).
- `GET /health/ready` → `200` khi PostgreSQL và MinIO (mọi bucket) sẵn sàng, ngược lại `503` + `Retry-After: 5`:

```json
{
  "status": "ready",
  "checks": {
    "database": {"status": "up", "latencyMs": 3.5, "reason": null},
    "storage": {"status": "up", "latencyMs": 4.1, "reason": null,
                "bucketsRequired": 3, "bucketsAvailable": 3},
    "ai": {"status": "disabled", "latencyMs": null, "reason": "not_implemented"}
  },
  "timestamp": "2026-12-18T16:01:00.130100Z"
}
```

`reason` (khi `down`): database `timeout | unreachable | authentication_failed | database_not_found | database_error`; storage `timeout | unreachable | permission_denied | bucket_missing | storage_error`.

Readiness **không** trả tên bucket, endpoint, host, user hay thông điệp lỗi của dependency (BE-03.1); chỉ có số bucket yêu cầu/sẵn sàng. Tên bucket thiếu chỉ ghi vào server log.

## 4a. API docs (Swagger/ReDoc/OpenAPI)

`/docs`, `/redoc`, `/openapi.json` bật mặc định khi `APP_ENV` là `development` hoặc `test`, tắt mặc định khi `APP_ENV=production` (trả 404). Ghi đè tường minh bằng `API_DOCS_ENABLED=true|false` (để trống = theo `APP_ENV`).

## 5. Chưa chốt (BE-05)

- Pagination server-side (hiện NOT_IMPLEMENTED; frontend phân trang phía client).
- Danh sách endpoint nghiệp vụ, payload từng màn hình. Upload ảnh: định hướng PO (D03) là `multipart/form-data`, ảnh lưu thật trong MinIO (frontend hiện gửi data URL trong JSON — điều chỉnh tại BE-05).
- Auth contract (`AuthSession` của frontend có `refreshToken`). Định hướng PO (D03): không JWT, không refresh token, access token opaque trong bộ nhớ, 3 role `ADMIN`/`FARMER`/`TECHNICIAN` — chốt contract tại BE-05, triển khai BE-06.
