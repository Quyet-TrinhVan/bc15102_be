# API Specification — AgriGuard AI Backend

> **Trạng thái tài liệu:** BE-08 (IN_REVIEW) — Demo Authentication, users/roles (chỉ đọc),
> master data (BE-06), AI detection, monitoring, hoạt động, proxy ảnh (BE-07) và **toàn bộ module
> nghiệp vụ** (BE-08: cảnh báo + alert engine, nhật ký, bảo trì, ảnh đính kèm, báo cáo, cài đặt,
> thông báo) đã **IMPLEMENTED** và kiểm chứng trên PostgreSQL + MinIO + model thật, uvicorn thật và
> Docker. Không còn endpoint **PLANNED**; tính năng không hỗ trợ được đánh dấu DEFERRED /
> REMOVED_FROM_DEMO. Tích hợp frontend: [FRONTEND_INTEGRATION_CHECKLIST.md](FRONTEND_INTEGRATION_CHECKLIST.md)
> (BE-09).
>
> Nguồn contract: HTTP adapter của frontend `bc15102_fe/src/services/api/index.ts` (path + method),
> kiểu dữ liệu `bc15102_fe/src/types/{entities,api,views}.ts` và hành vi mock
> `bc15102_fe/src/services/mock/*.ts`. Ánh xạ chi tiết: [FRONTEND_BACKEND_MAPPING.md](FRONTEND_BACKEND_MAPPING.md).
> Luồng nhận diện, lưu ảnh, đếm và cảnh báo: [DETECTION_WORKFLOW.md](DETECTION_WORKFLOW.md).
> Database: [DATABASE_DESIGN.md](../architecture/DATABASE_DESIGN.md).

## 1. Trạng thái

| Trạng thái | Ý nghĩa |
|---|---|
| IMPLEMENTED | Có trong code và đã kiểm chứng |
| PLANNED | Thiết kế xong, triển khai ở task ghi kèm (BE-06/07/08) |
| DEFERRED | Có use case nhưng hoãn; cần PO quyết định hoặc điều kiện (OD-xx) |
| REMOVED_FROM_DEMO | Frontend có nhưng không hỗ trợ trong demo (PO D03 hoặc đề xuất OD-xx); route **không** được đăng ký |

## 2. Quy ước chung (ADR-024, ADR-030, RESPONSE_STANDARD)

- Base URL: `/api/v1` (frontend `VITE_API_BASE_URL` = `https://<host>/api/v1`). Path trong tài liệu
  bỏ prefix.
- Success trả **trực tiếp** typed schema; danh sách trả **JSON array** (không envelope, không
  pagination — frontend phân trang phía client). Field `camelCase`; enum `UPPER_CASE`.
- `id` và mọi tham chiếu `*Id` là **chuỗi số** (`"42"`). Request chấp nhận chuỗi số.
- Thời gian ISO 8601 có offset (`2026-12-18T07:00:00+07:00` hoặc `Z`); ngày `YYYY-MM-DD` hiểu theo
  lịch Asia/Ho_Chi_Minh; `from`/`to` là khoảng đóng theo ngày.
- Query mảng lặp lại tham số (`stationIds=1&stationIds=2`); frontend tự bỏ tham số rỗng và `ALL`.
- Tạo mới → `201`; cập nhật → `200` trả bản ghi; xóa → `204` không body; hành động (`/acknowledge`,
  `/status`…) → `200` trả bản ghi; `/read`, `/logout` → `204`.
- Lỗi: error body chuẩn (`detail`, `errors`, `error.code`, `request_id`) + header `X-Request-ID`.
  Frontend đọc `detail`/`errors` và map HTTP status → `ApiErrorCode` (400/422 VALIDATION, 401, 403,
  404, 409, 501).
- Xác thực: `Authorization: Bearer <accessToken>` cho mọi endpoint trừ `POST /auth/login`, health và
  `/info`.
- Upload: `multipart/form-data` (DET-02, ALT-08, JRN-06; cần `python-multipart` — PO phê duyệt tại
  BE-07). ALT-08/JRN-06: đúng một part `file`, bắt buộc `Content-Length`.
- URL ảnh (`imageRef`, `annotatedImageRef`, `url`) là URL tuyệt đối ngắn hạn sinh khi trả response
  (DETECTION_WORKFLOW §6). Ví dụ JSON trong tài liệu là **minh họa** (illustrative), không phải dữ
  liệu thật.

Lỗi chung cho mọi endpoint có xác thực (không lặp lại trong bảng):
`401 AUTHENTICATION_REQUIRED` (thiếu header `Authorization: Bearer`, kèm `WWW-Authenticate: Bearer`),
`401 SESSION_INVALID` (token sai, đã logout, hết hạn hoặc backend đã restart),
`403 PERMISSION_DENIED` (role thiếu permission), `503 AUTH_DISABLED` (demo auth tắt),
`422 VALIDATION_ERROR`, `500 INTERNAL_SERVER_ERROR`, `503 DATABASE_UNAVAILABLE`. Endpoint có `{id}`:
`404 <ENTITY>_NOT_FOUND` — id không phải số nguyên dương cũng trả 404 (không lộ định dạng id).

Error code đã thêm ở BE-06 (`configs/exceptions.py`): `INVALID_CREDENTIALS`, `SESSION_INVALID`,
`AUTH_DISABLED`, `TOO_MANY_LOGIN_ATTEMPTS` (429 + `Retry-After`), `USER_NOT_FOUND`,
`REGION_NOT_FOUND`, `REGION_REQUIRED`, `FARM_NOT_FOUND`, `FARM_CODE_EXISTS`, `FARM_IN_USE`,
`PLOT_NOT_FOUND`, `PLOT_CODE_EXISTS`, `PLOT_IN_USE`, `PLOT_NOT_IN_FARM`, `STATION_NOT_FOUND`,
`STATION_CODE_EXISTS`, `STATION_HAS_HISTORY`, `DEVICE_CODE_EXISTS`, `DEVICE_STATUS_NOT_MANUAL`,
`TRAP_SESSION_NOT_FOUND`, `TRAP_SESSION_CLOSED`, `TRAP_SESSION_CONFLICT`,
`INVALID_TRAP_SESSION_TIME`. Lỗi gắn với field có `errors: {"<field>": "<message>"}`.

Error code thêm ở BE-08: `THRESHOLDS_NOT_CONFIGURED` (503), `SETTINGS_NOT_CONFIGURED` (503),
`INVALID_THRESHOLDS` (422), `ALERT_NOT_FOUND`, `INVALID_STATUS_TRANSITION` (422),
`RESOLUTION_NOTE_REQUIRED` (422), `INVALID_ASSIGNEE` (422), `ATTACHMENT_LIMIT_REACHED` (409),
`ATTACHMENT_NOT_FOUND`, `JOURNAL_NOT_FOUND`, `JOURNAL_TYPE_LOCKED` (422), `TRAP_SESSION_HAS_IMAGES`
(409), `MAINTENANCE_NOT_FOUND`, `REPORT_NOT_FOUND`, `REPORT_FILE_NOT_FOUND` (404),
`NOTIFICATION_NOT_FOUND`.

## 3. Phân quyền (role → permission)

**IMPLEMENTED (BE-06)** — cấu hình tĩnh `src/modules/auth/accounts.py`, kiểm tra bằng
`require_permission(...)` ở router. Ma trận xuất phát từ frontend `DEFAULT_ROLES`
(`src/mocks/seed/constants.ts`) và được **thu hẹp** theo vai trò PO mô tả trong BE-06 ("không cấp
quyền quá rộng chỉ để frontend hoạt động"). Backend kiểm tra permission ở mọi endpoint ghi; frontend
ẩn nút chỉ là UX. `users:manage` và `demo:reset` **không tồn tại** ở backend (tính năng
REMOVED_FROM_DEMO), nên các nút này tự ẩn trên frontend (component `Can`).

Khác biệt so với frontend `DEFAULT_ROLES` (frontend sẽ đọc `role.permissions` từ `/auth/me`, nên
nút tự ẩn theo backend):

- FARMER **không** có `farm:write` (PO: chủ vườn chỉ xem vườn/lô/trạm) và **không** có
  `station:sync` (PO không liệt kê; STA-08 DEFERRED).
- TECHNICIAN **không** có `settings:thresholds`, `settings:schedule` — **quyết định PO (OD-16 → D01
  BE-07, D02 BE-08):** chỉ ADMIN đổi ngưỡng cảnh báo, cài đặt chung và lịch chụp chung; TECHNICIAN
  đổi cấu hình và lịch chụp **của trạm** (STA-07, `station:write`) và quản lý bảo trì.
- SET-03 (tùy chọn thông báo, gồm `minAlertLevel` quyết định cảnh báo nào được phát sinh) dùng
  `settings:thresholds` (chỉ ADMIN, D02) — khác mock (mọi người dùng).
- Thay tấm bẫy / đóng phiên bẫy dùng `station:write` (không thêm permission mới).

| Permission | ADMIN | FARMER | TECHNICIAN | Endpoint |
|---|:-:|:-:|:-:|---|
| `farm:write` | ✓ | | | FARM-03/04/05, PLOT-03/04 |
| `farm:delete` | ✓ | | | FARM-06, PLOT-05 |
| `station:write` | ✓ | | ✓ | STA-03/04/05/07, TRAP-01/02 |
| `station:sync` | ✓ | | ✓ | STA-08 (DEFERRED) |
| `maintenance:write` | ✓ | | ✓ | STA-12/13 |
| `detection:run` | ✓ | ✓ | ✓ | DET-02/04 |
| `detection:verify` | ✓ | ✓ | ✓ | DET-03 |
| `alert:manage` | ✓ | ✓ | ✓ | ALT-04/06/07/08 |
| `alert:assign` | ✓ | | ✓ | ALT-05 |
| `journal:write` | ✓ | ✓ | ✓ | JRN-03/04/06/07 (xóa ảnh là sửa nhật ký) |
| `journal:delete` | ✓ | ✓ | | JRN-05 |
| `report:export` | ✓ | ✓ | ✓ | RPT-02/05 |
| `settings:thresholds` | ✓ | | | SET-02, SET-03 (D02) |
| `settings:schedule` | ✓ | | | SET-04 (D02) |
| `users:manage` | — | — | — | (REMOVED_FROM_DEMO) |
| `demo:reset` | — | — | — | (REMOVED_FROM_DEMO) |

Mọi endpoint đọc (GET) chỉ yêu cầu đăng nhập. Không có phân quyền theo phạm vi vườn trong demo
(frontend mock cũng không lọc theo `farmIds`).

## 4. Endpoint inventory

### 4.1. System

| ID | Method | Path | Mục đích | Auth | Success | Status |
|---|---|---|---|---|---|---|
| SYS-01 | GET | `/health/live` (ngoài prefix) | Liveness | — | 200 | IMPLEMENTED |
| SYS-02 | GET | `/health/ready` (ngoài prefix) | Readiness DB + storage | — | 200 / 503 | IMPLEMENTED |
| SYS-03 | GET | `/info` | Tên, phiên bản, môi trường | — | 200 | IMPLEMENTED |

### 4.2. Authentication & users — BE-06

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|
| AUTH-01 | POST | `/auth/login` | Đăng nhập demo | — | JSON `LoginRequest` | 200 `AuthSessionResponse` | 401 `INVALID_CREDENTIALS`; 429 `TOO_MANY_LOGIN_ATTEMPTS`; 503 `AUTH_DISABLED` | `authService.login` | IMPLEMENTED |
| AUTH-02 | GET | `/auth/me` | Phiên hiện tại | đăng nhập | — | 200 `AuthSessionResponse` | 401 | `authService.me` | IMPLEMENTED |
| AUTH-03 | POST | `/auth/logout` | Hủy token | đăng nhập | — | 204 | — | `authService.logout` | IMPLEMENTED |
| AUTH-04 | PUT | `/auth/me` | Sửa hồ sơ | — | — | — | — | `updateProfile` | REMOVED_FROM_DEMO (OD-02: hồ sơ nằm trong cấu hình) |
| AUTH-05 | POST | `/auth/change-password` | Đổi mật khẩu | — | — | — | — | `changePassword` | REMOVED_FROM_DEMO (D03) |
| AUTH-06 | POST | `/auth/forgot-password` | Quên mật khẩu | — | — | — | — | `forgotPassword` | REMOVED_FROM_DEMO (D03) |
| AUTH-07 | POST | `/auth/reset-password` | Đặt lại mật khẩu | — | — | — | — | `resetPassword` | REMOVED_FROM_DEMO (D03) |
| USR-01 | GET | `/users` | Danh sách demo account (tên người phụ trách, người xác minh) | đăng nhập | — | 200 `UserResponse[]` | — | `userService.list` | IMPLEMENTED |
| USR-02 | GET | `/users/{id}` | Một demo account | đăng nhập | — | 200 `UserResponse` | 404 | `userService.get` | IMPLEMENTED |
| USR-03..05 | POST/PUT/DELETE | `/users`, `/users/{id}` | CRUD người dùng | — | — | — | — | `create/update/remove` | REMOVED_FROM_DEMO (D03) |
| ROLE-01 | GET | `/roles` | Danh sách role + permission (tĩnh) | đăng nhập | — | 200 `RoleResponse[]` | — | `userService.listRoles` | IMPLEMENTED |
| ROLE-02 | PUT | `/roles/{code}/permissions` | Sửa quyền | — | — | — | — | `updateRolePermissions` | REMOVED_FROM_DEMO (ma trận tĩnh) |

**Demo authentication contract** (ADR-012, ADR-028, ADR-029; D03):

- Bật khi `DEMO_AUTH_ENABLED=true`; tắt → mọi endpoint cần xác thực trả `503 AUTH_DISABLED`.
  `APP_ENV=production` + `DEMO_AUTH_ENABLED=true` bị **từ chối khi khởi động**; service tự tắt ở
  production kể cả khi validation bị bỏ qua.
- Tài khoản: 3 tài khoản cấu hình sẵn (OD-02): `DEMO_{ADMIN,FARMER,TECHNICIAN}_EMAIL` (mặc định
  `admin@agriguard.demo`… như frontend) và `DEMO_{ADMIN,FARMER,TECHNICIAN}_PASSWORD`. Username cố
  định `admin`/`farmer`/`technician`; id `usr_admin`/`usr_farmer`/`usr_technician`. Khi bật: mỗi
  mật khẩu bắt buộc, không phải placeholder `change_me…`, ≥ 8 ký tự (≥ 12 khi `APP_ENV=demo`), ba
  mật khẩu và ba email khác nhau. **Mật khẩu chỉ nằm trong `.env`** (`SecretStr`), không sao chép
  mật khẩu của frontend, không ghi vào tài liệu/Git. Frontend bỏ mật khẩu hardcode trong
  `src/config/demoAccounts.ts` ở BE-09 (OD-01).
- Giới hạn đăng nhập sai: `DEMO_AUTH_LOGIN_MAX_FAILURES` lần trong `DEMO_AUTH_LOGIN_WINDOW_SECONDS`
  giây theo cặp (IP client, identifier) → `429 TOO_MANY_LOGIN_ATTEMPTS` + `Retry-After`. Bộ nhớ có
  giới hạn; đăng nhập thành công xóa bộ đếm.
- `identifier` = email hoặc username, không phân biệt hoa thường; so sánh mật khẩu constant-time
  (`hmac.compare_digest`); hashing production DEFERRED (ADR-013). Sai tài khoản hay sai mật khẩu đều
  trả cùng `401 INVALID_CREDENTIALS` ("Tên đăng nhập hoặc mật khẩu không đúng.").
- Token opaque `secrets.token_urlsafe(32)`; store chỉ giữ SHA-256 của token. Session trong bộ nhớ
  (một worker), hết hạn tuyệt đối sau `DEMO_AUTH_SESSION_TTL_SECONDS` (mặc định 24 giờ) hoặc
  `DEMO_AUTH_REMEMBER_TTL_SECONDS` khi `remember=true` (mặc định 7 ngày, tối đa 30 ngày); tối đa
  `DEMO_AUTH_MAX_SESSIONS` (loại session hết hạn trước, rồi cũ nhất). Không refresh token; logout
  xóa session; restart backend → mọi người đăng nhập lại (đã kiểm chứng bằng test HTTP thật).
- Swagger UI (`/docs`, chỉ development/test): nút **Authorize** (scheme `DemoBearer`) nhận
  `accessToken` từ AUTH-01.
- Không log token, mật khẩu, header `Authorization`.
- Business modules chỉ phụ thuộc `CurrentUser` (`id`, `role`, `permissions`, `fullName`).

`LoginRequest`: `{ "identifier": string (1..254), "password": string (1..256), "remember": boolean }`.

`AuthSessionResponse` (frontend `AuthSession`; **ADAPT**: bỏ `refreshToken`):

```json
{
  "accessToken": "<opaque>",
  "expiresAt": "2026-12-19T09:00:00Z",
  "remember": true,
  "user": {
    "id": "usr_technician", "email": "technician@agriguard.demo", "username": "technician",
    "fullName": "Lê Thị Mai", "phone": "", "roleCode": "TECHNICIAN",
    "organization": "Tổ kỹ thuật BVTV (demo)", "title": "Cán bộ kỹ thuật", "status": "ACTIVE",
    "avatarColor": "#0E7490", "farmIds": [], "createdAt": "2026-12-19T00:00:00Z",
    "lastLoginAt": "2026-12-19T02:00:00Z"
  },
  "role": {
    "id": "role_technician", "code": "TECHNICIAN", "name": "Cán bộ kỹ thuật",
    "description": "…", "permissions": ["station:write", "detection:run", "…"]
  }
}
```

(minh họa; `user.id` là id ổn định của demo account, dùng làm actor trong mọi cột `*_by`;
`lastLoginAt` chỉ lưu trong bộ nhớ; `farmIds` luôn rỗng vì không phân quyền theo vườn — OD-02).

### 4.3. Master data — BE-06

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | Entities | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| REG-01 | GET | `/regions` | Vùng trồng | đăng nhập | — | 200 `Region[]` | — | regions | `farmService.listRegions` | IMPLEMENTED |
| FARM-01 | GET | `/farms` | Danh sách vườn + tóm tắt | đăng nhập | query `search`, `status` | 200 `FarmSummary[]` (theo `code`) | — | farms, plots, stations, alerts, detections | `farmService.list` | IMPLEMENTED |
| FARM-02 | GET | `/farms/{id}` | Chi tiết vườn | đăng nhập | — | 200 `FarmSummary` | 404 | như trên | `farmService.get` | IMPLEMENTED |
| FARM-03 | POST | `/farms` | Tạo vườn | `farm:write` | `FarmInput` | 201 `Farm` | 409 `FARM_CODE_EXISTS` | farms, activities | `farmService.create` | IMPLEMENTED |
| FARM-04 | PUT | `/farms/{id}` | Sửa vườn | `farm:write` | `FarmInput` | 200 `Farm` | 409 `FARM_CODE_EXISTS` | farms | `farmService.update` | IMPLEMENTED |
| FARM-05 | PATCH | `/farms/{id}/image` | Đổi ảnh vườn | `farm:write` | `{imageRef}` chỉ `illustration:<variant>` | 200 `Farm` | 422 với data URL | farms | `farmService.updateImage` | IMPLEMENTED cho `illustration:<variant>`; ảnh tải lên DEFERRED (OD-07) |
| FARM-06 | DELETE | `/farms/{id}` | Xóa vườn | `farm:delete` | — | 204 | 409 `FARM_IN_USE` | farms, plots | `farmService.remove` | IMPLEMENTED |
| PLOT-01 | GET | `/plots` | Lô theo vườn | đăng nhập | query `farmId` | 200 `Plot[]` (theo `code`) | — | plots | `plotService.list` | IMPLEMENTED |
| PLOT-02 | GET | `/plots/{id}` | Chi tiết lô | đăng nhập | — | 200 `Plot` | 404 | plots | `plotService.get` | IMPLEMENTED |
| PLOT-03 | POST | `/plots` | Tạo lô | `farm:write` | `PlotInput` | 201 `Plot` | 404 farm; 409 `PLOT_CODE_EXISTS` | plots | `plotService.create` | IMPLEMENTED |
| PLOT-04 | PUT | `/plots/{id}` | Sửa lô | `farm:write` | `PlotInput` | 200 `Plot` | 409 `PLOT_CODE_EXISTS` | plots | `plotService.update` | IMPLEMENTED |
| PLOT-05 | DELETE | `/plots/{id}` | Xóa lô | `farm:delete` | — | 204 | 409 `PLOT_IN_USE` | plots | `plotService.remove` | IMPLEMENTED |
| STA-01 | GET | `/stations` | Danh sách trạm + snapshot | đăng nhập | query `search`, `farmId`, `plotId`, `deviceStatus`, `riskLevel` | 200 `StationSnapshot[]` (theo `code`) | — | stations, plots, farms, trap_sessions, trap_images, detections, alert_thresholds | `stationService.list` | IMPLEMENTED |
| STA-02 | GET | `/stations/{id}` | Snapshot một trạm | đăng nhập | — | 200 `StationSnapshot` | 404 | như trên | `stationService.get` | IMPLEMENTED |
| STA-03 | POST | `/stations` | Tạo trạm (+ cấu hình, phiên bẫy ACTIVE đầu tiên, activity); **không** tạo bảo trì "Lắp đặt" (BE-06, xem ghi chú) | `station:write` | `StationInput` | 201 `Station` | 409 `STATION_CODE_EXISTS`, `DEVICE_CODE_EXISTS`; 422 `PLOT_NOT_IN_FARM`, `DEVICE_STATUS_NOT_MANUAL` | stations, station_configs, trap_sessions, activities | `stationService.create` | IMPLEMENTED |
| STA-04 | PUT | `/stations/{id}` | Sửa trạm | `station:write` | `StationInput` | 200 `Station` | 409 code / `DEVICE_CODE_EXISTS`; 409 `STATION_HAS_HISTORY` khi đổi vườn/lô của trạm đã có lịch sử; 422 `DEVICE_STATUS_NOT_MANUAL` | stations, station_configs | `stationService.update` | IMPLEMENTED |
| STA-05 | DELETE | `/stations/{id}` | Xóa trạm chưa có lịch sử (ảnh, cảnh báo, nhật ký, báo cáo, bảo trì); cấu hình và phiên bẫy rỗng bị xóa theo | `station:write` | — | 204 | 409 `STATION_HAS_HISTORY` | như STA-03 | `stationService.remove` | IMPLEMENTED |
| STA-06 | GET | `/stations/{id}/configuration` | Cấu hình thiết bị | đăng nhập | — | 200 `StationConfiguration` | 404 | station_configs | `getConfiguration` | IMPLEMENTED |
| STA-07 | PUT | `/stations/{id}/configuration` | Sửa cấu hình (cấu hình mong muốn; không có xác nhận từ thiết bị — OD-04) | `station:write` | `StationConfigInput` | 200 `StationConfiguration` | 409 `DEVICE_CODE_EXISTS` | station_configs | `updateConfiguration` | IMPLEMENTED |
| STA-08 | POST | `/stations/{id}/sync` | "Đồng bộ thiết bị" | `station:sync` | — | 200 `SyncResult` | — | stations | `stationService.sync` | DEFERRED (OD-04: không có thiết bị/gateway thật) |
| STA-09 | GET | `/stations/{id}/images` | Ảnh của trạm, mới nhất trước | đăng nhập | query `trapSessionId`, `from`, `to`, `limit` (mặc định 200, tối đa 500) | 200 `CaptureImage[]` (kèm `detectionId`, `verification`) | 404 | trap_images, detections | `listImages` | IMPLEMENTED (BE-07) |
| STA-10 | GET | `/stations/{id}/trap-sessions` | Phiên bẫy + tóm tắt (mới nhất trước) | đăng nhập | — | 200 `TrapSessionSummary[]` | 404 | trap_sessions, detections, journals | `listTrapSessions` | IMPLEMENTED (BE-06; `recordCount`/`maxCount`… = 0 tới BE-07) |
| TRAP-01 | POST | `/stations/{id}/trap-sessions` | Thay tấm bẫy: đóng phiên ACTIVE tại `startedAt` và mở phiên mới (hoặc mở phiên khi trạm chưa có phiên ACTIVE) | `station:write` | `TrapSessionCreateRequest` (body tùy chọn) | 201 `TrapSession` | 404; 422 `INVALID_TRAP_SESSION_TIME`; 409 `TRAP_SESSION_CONFLICT` | trap_sessions, activities | — (mới, ADAPT BE-09) | IMPLEMENTED |
| TRAP-02 | POST | `/trap-sessions/{id}/close` | Đóng phiên bẫy (không mở phiên mới) | `station:write` | `TrapSessionCloseRequest` (body tùy chọn) | 200 `TrapSession` | 404 `TRAP_SESSION_NOT_FOUND`; 409 `TRAP_SESSION_CLOSED`; 422 `INVALID_TRAP_SESSION_TIME` | trap_sessions | — (mới, ADAPT BE-09) | IMPLEMENTED |
| STA-11 | GET | `/stations/{id}/maintenance` | Nhật ký bảo trì (mới trước) | đăng nhập | — | 200 `MaintenanceRecord[]` | 404 `STATION_NOT_FOUND` | maintenance_records | `listMaintenance` | IMPLEMENTED (BE-08) |
| STA-12 | POST | `/stations/{id}/maintenance` | Thêm bảo trì | `maintenance:write` | `MaintenanceInput` (`stationId` tùy chọn, phải khớp path; `performedAt` có offset, không ở tương lai) | 201 `MaintenanceRecord` | 404; 422 | maintenance_records, activities | `addMaintenance` | IMPLEMENTED (BE-08) |
| STA-13 | DELETE | `/maintenance/{id}` | Xóa bảo trì | `maintenance:write` | — | 204 | 404 `MAINTENANCE_NOT_FOUND` | maintenance_records, activities | `removeMaintenance` | IMPLEMENTED (BE-08) |

Validation (IMPLEMENTED, BE-06): `code` trim + upper, khớp `^[A-Z0-9][A-Z0-9._-]*$`, ≤ 32;
`name` 1..200; vườn `0 < areaHa ≤ 10000`, lô `0 < areaHa ≤ 1000` (theo form frontend);
`lat ∈ [-90,90]`, `lng ∈ [-180,180]`; `plantingYear ∈ [1980, năm hiện tại]` (lịch
Asia/Ho_Chi_Minh); `0 ≤ treeCount ≤ 100000`; `plotId` phải thuộc `farmId`; `captureTimes` dạng
`HH:mm`, không trùng (trả về đã sắp xếp); mã lô duy nhất trong một vườn; mã trạm và `deviceCode`
(khác rỗng) duy nhất toàn hệ thống. `FarmInput` không có `regionId` → backend gán vùng duy nhất trong
PostgreSQL; không có vùng hoặc có nhiều vùng → `422 REGION_REQUIRED` (OD-08). Snapshot
(`StationSnapshot`, `FarmSummary`) tính theo DETECTION_WORKFLOW §8.1. BE-08 điền
`latestRecord` (quan sát `VERIFIED`/`ADJUSTED` mới nhất của trạm, mọi phiên — như mock; không bao giờ
`PENDING`/`REJECTED`) và `latestImage` (ảnh của quan sát đó, `imageRef` ký ngắn hạn); trạm chưa có
quan sát → cả hai `null`. Field mới `hasCurrentData` (có quan sát trong phiên `ACTIVE`);
`latestCount`/`riskLevel` vẫn tính theo phiên `ACTIVE` (0/`NORMAL` khi không có dữ liệu — dùng
`hasCurrentData` để phân biệt). Một truy vấn cho mọi trạm (không N+1). `FarmSummary.openAlerts` đếm
cảnh báo chưa `RESOLVED`.

Bảo trì (BE-08, D02): ghi lịch sử, **không** đổi `deviceStatus`, `batteryPercent`, `lastSyncAt`,
`syncStatus` (không có thiết bị thật — OD-04); bảng không có cột người tạo, người ghi nằm trong
activity `MAINTENANCE`. Thay tấm bẫy không phải bảo trì: dùng TRAP-01 hoặc nhật ký
`TRAP_REPLACEMENT` (JRN-03).

Ghi chú BE-06:

- **Trạng thái thiết bị** (`deviceStatus`): người dùng chỉ được đặt `OFFLINE`, `MAINTENANCE`,
  `ERROR`. `ONLINE` chỉ do thiết bị báo về (chưa có — OD-04) → `422 DEVICE_STATUS_NOT_MANUAL`
  (giữ nguyên `ONLINE` có sẵn thì được phép). Trạm mới: `syncStatus = NEVER`, `batteryPercent`,
  `signalLabel`, `lastSyncAt`, `lastCaptureAt` = `null` (**ADAPT**: frontend phải chấp nhận `null`).
- **STA-03 không tạo bản ghi bảo trì "Lắp đặt"** (khác thiết kế BE-05): bản ghi đó khẳng định một
  lần lắp đặt vật lý chưa diễn ra và sẽ chặn xóa trạm (bảo trì là lịch sử). Bảo trì do người dùng
  ghi ở BE-08 (STA-12).
- **Phiên bẫy** (TRAP-01/02): khoảng nửa mở `[startedAt, endedAt)`, không chồng lấn, tối đa một
  phiên ACTIVE mỗi trạm (khóa hàng `stations` + partial unique index). `startedAt`/`endedAt` có
  offset bắt buộc, không ở tương lai (cho phép lệch đồng hồ 5 phút), sau thời điểm bắt đầu của phiên
  đang đóng và sau ảnh chụp cuối cùng của phiên đó. Mã `TS-<mã trạm>-<YYYYMMDD giờ VN>`, thêm `-2`,
  `-3`… nếu trùng.

`TrapSessionCreateRequest`: `{ "startedAt"?: datetime (mặc định: bây giờ), "trapType"?: string ≤ 200,
"note"?: string }`. `TrapSessionCloseRequest`: `{ "endedAt"?: datetime (mặc định: bây giờ),
"note"?: string (thay ghi chú khi có) }`. `TrapSession` (frontend `TrapSession`; **ADAPT**: bỏ
`imageSeed`): `{ id, code, stationId, startedAt, endedAt, status, trapType, journalId, note, origin }`.
`origin` (BE-10A.1): `FIELD` = phiên bẫy thật tại vườn; `DEMO_HISTORICAL` = phiên lịch sử DEMO do backend tự tạo
khi nhập quan sát quá khứ (luôn `CLOSED`, `trapType` rỗng, mã `TS-<trạm>-<YYYYMMDD>-DEMO`).

### 4.4. AI detection & monitoring — BE-07

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | Entities | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| DET-01 | GET | `/detections/samples` | Ảnh mẫu thật (catalog `samples/manifest.json` trong MinIO, nhập bằng `scripts.import_sample_images` — D04) | đăng nhập | — | 200 `SampleImage[]` (`key` = sampleId, `imageRef` ký ngắn hạn, `stationId`/`expectedCount` = `null`) | 503 `SAMPLE_UNAVAILABLE` (manifest hỏng) | — (MinIO) | `detectionService.listSamples` | IMPLEMENTED (`[]` khi chưa nhập mẫu) |
| DET-02 | POST | `/detections/analyze` | Upload ảnh hoặc chọn ảnh mẫu → inference YOLO thật → kết quả nháp `PENDING` | `detection:run` | multipart (dưới) | 201 `AnalyzeImageResult` (`duplicate: false`); 200 nếu ảnh trùng còn nháp (`duplicate: true`) | 404 `STATION_NOT_FOUND`, `SAMPLE_NOT_FOUND`; 409 `IMAGE_ALREADY_PROCESSED`, `TRAP_SESSION_CONFLICT`; 411 `UPLOAD_SIZE_REQUIRED`; 413 `IMAGE_TOO_LARGE`; 415 `UNSUPPORTED_IMAGE_TYPE`; 422 `INVALID_IMAGE_SOURCE`, `INVALID_CAPTURE_TIME`, `TRAP_SESSION_NOT_FOUND`, ảnh hỏng/quá kích thước; 503 `AI_DISABLED`, `MODEL_NOT_READY`, `INFERENCE_BUSY`, `INFERENCE_TIMEOUT`, `STORAGE_*`; 500 `INFERENCE_FAILED` | trap_images, detections, detection_boxes, activities; MinIO | `detectionService.analyze` | IMPLEMENTED |
| DET-03 | POST | `/detections/{id}/confirm` | Xác minh / hiệu chỉnh / loại bỏ → bản ghi giám sát → alert engine (BE-08) | `detection:verify` | JSON `SaveDetectionPayload` | 200 `SaveDetectionResult` (`alert` thật hoặc `null`; `unchanged: true` khi gửi lại y hệt) | 404 `DETECTION_NOT_FOUND`; 409 `DETECTION_ALREADY_CONFIRMED`; 422 `DETECTION_MISMATCH`, `VERIFICATION_MISMATCH`, `INVALID_BOUNDING_BOX`; 503 `THRESHOLDS_NOT_CONFIGURED`, `SETTINGS_NOT_CONFIGURED` | detections, detection_boxes, activities, alerts, alert_events, notifications | `detectionService.save` | IMPLEMENTED (alert engine BE-08) |
| DET-04 | DELETE | `/detections/{id}` | Bỏ kết quả nháp và ảnh của nó (ảnh mẫu giữ nguyên) | `detection:run` | — | 204 | 404; 409 `DETECTION_NOT_PENDING` | detections, detection_boxes, trap_images, activities; MinIO | `detectionService.discard` | IMPLEMENTED |
| DET-05 | GET | `/detections` | Kết quả nhận diện mới nhất | đăng nhập | query `farmId`, `plotId`, `stationId`, `trapSessionId`, `verification` (`PENDING`/`VERIFIED`/`ADJUSTED`/`REJECTED`/`ALL`; mặc định: không gồm `PENDING`), `from`, `to`, `limit` (≤ 500) | 200 `LatestDetectionItem[]` (mới nhất trước) | 422 | detections, trap_images, stations | `detectionService.list` | IMPLEMENTED |
| DET-06 | GET | `/detections/{id}` | Chi tiết kết quả | đăng nhập | — | 200 `DetectionWithContext` | 404 | như trên | `detectionService.get` | IMPLEMENTED |
| MON-01 | GET | `/monitoring/summary` | Chỉ số dashboard | đăng nhập | query `farmId` | 200 `DashboardMetrics` | — | nhiều bảng (đọc) | `getDashboardMetrics` | IMPLEMENTED |
| MON-02 | GET | `/monitoring/trend` | Xu hướng theo trạm | đăng nhập | query `granularity` (`day`/`week`/`month`), `metric` (`trap`/`new`), `from`, `to` (mặc định 30 ngày), `farmId`, `plotId`, `stationIds[]` | 200 `TrendData` | — | detections, trap_images, stations, alert_thresholds | `getTrend` | IMPLEMENTED |
| MON-03 | GET | `/monitoring/records` | Lịch sử quan sát | đăng nhập | `MonitoringFilter` (`farmId`, `plotId`, `stationId`, `trapSessionId`, `verification`, `riskLevel`, `from`, `to`) | 200 `MonitoringRow[]` | — | như trên | `listRecords` | IMPLEMENTED |
| MON-04 | GET | `/monitoring/stats` | Thống kê theo phiên bẫy | đăng nhập | `MonitoringFilter` | 200 `MonitoringStats` | — | như trên | `getStats` | IMPLEMENTED |
| MON-05 | GET | `/monitoring/plots` | So sánh lô | đăng nhập | `MonitoringFilter` | 200 `PlotComparisonItem[]` | — | như trên | `comparePlots` | IMPLEMENTED |
| MON-06 | GET | `/activities` | Hoạt động gần đây | đăng nhập | query `farmId`, `limit` (mặc định 50, tối đa 200) | 200 `Activity[]` | — | activities | `listActivities` | IMPLEMENTED |

**DET-02 request** (`multipart/form-data`, **ADAPT** — thay `AnalyzeImagePayload` JSON + data URL):

| Field | Kiểu | Bắt buộc | Quy tắc |
|---|---|---|---|
| `file` | file | một trong `file`/`sampleId` | JPEG hoặc PNG theo **nội dung** (không theo đuôi tệp; WEBP → 415); ≤ `MAX_UPLOAD_SIZE_MB` (10 MB); ≤ `MAX_IMAGE_WIDTH`×`MAX_IMAGE_HEIGHT`; ảnh gốc không nén lại phía client (bỏ `compressImage` — ADAPT). Tên tệp chỉ là metadata đã làm sạch, không dùng làm object key |
| `sampleId` | string | một trong `file`/`sampleId` | `key` từ DET-01; backend **sao chép** bytes của ảnh mẫu sang object `trap-images/…` mới (discard không xóa ảnh mẫu) |
| `stationId` | string số | có | Trạm tồn tại |
| `capturedAt` | ISO 8601 có offset | không | Thời điểm chụp; không sau `now + 5 phút`. **Chế độ thường** (`DEMO_HISTORICAL_OBSERVATIONS_ENABLED=false`): phải nằm trong `[startedAt, endedAt)` của một phiên bẫy của trạm (kể cả phiên đã đóng), `capturedAtSource = "CLIENT"`. **Chế độ quan sát lịch sử DEMO** (BE-10A.1, cờ = `true`): là *thời điểm quan sát do người dùng chọn*, được phép trong quá khứ, `capturedAtSource = "DEMO_OBSERVATION"`; nếu không có phiên chứa thời điểm, backend tự tạo phiên `DEMO_HISTORICAL` đã đóng (DETECTION_WORKFLOW §12). Thiếu → dùng giờ nhận, `capturedAtSource = "UPLOAD_TIME"` (cả hai chế độ) |
| `source` | `UPLOAD`/`SAMPLE` | không | Nếu gửi thì phải khớp (`SAMPLE` ⇔ có `sampleId`) |

Ràng buộc request: bắt buộc header `Content-Length` (411 nếu thiếu); vượt `MAX_UPLOAD_SIZE_MB` + 64 KiB → 413 trước khi đọc body; chỉ nhận `multipart/form-data` (hoặc `application/x-www-form-urlencoded` khi chọn ảnh mẫu không có file); tối đa 1 file, các field khác ≤ 4 KiB; field lạ hoặc lặp → 422. Trùng ảnh (chế độ thường, và mọi request **không** gửi `capturedAt`): cùng `(trapSessionId, sha256)` — bản nháp còn `PENDING` → 200 trả lại bản nháp (`duplicate: true`), đã xác minh/loại bỏ → 409 `IMAGE_ALREADY_PROCESSED`; hai request đồng thời cùng ảnh → một 201, một 200 (unique constraint + compensation). Upload thủ công **không** cập nhật `stations.last_sync_at`/`sync_status` (D02).

**Quan sát lịch sử DEMO (BE-10A.1).** Khi cờ bật và request có `capturedAt`:

- Định danh trùng = `(stationId, capturedAt, sha256)`: cùng ảnh ở thời điểm khác (ngày/giờ khác) là quan sát
  mới; cùng trạm + cùng thời điểm + cùng ảnh → bản nháp `PENDING` trả lại (200, `duplicate: true`) hoặc 409
  `IMAGE_ALREADY_PROCESSED` nếu đã xác minh/loại bỏ. Bảo đảm bởi unique index một phần trong PostgreSQL
  (`uq_trap_images_demo_observation`), không chỉ SELECT phía ứng dụng; hai request đồng thời → một 201, một 200.
- Thời điểm sau `now + 5 phút` → 422 `INVALID_CAPTURE_TIME` ("Thời điểm quan sát không được ở tương lai.").
- Ngày hôm nay sau phiên cuối mà trạm không có phiên đang mở (đuôi mở) → 422 `TRAP_SESSION_NOT_FOUND` — backend
  không tự tạo phiên "đang diễn ra"; hãy bắt đầu phiên bẫy (TRAP-01).
- Cờ tắt và không có phiên chứa thời điểm → 422 `TRAP_SESSION_NOT_FOUND` kèm gợi ý "Chế độ quan sát lịch sử DEMO
  đang tắt trên máy chủ."
- Phản hồi có thêm `trapSession` (`TrapSession`, gồm `origin`) — phiên mà quan sát được gắn vào (có sẵn hoặc vừa tạo).
- Nhật ký hoạt động ghi rõ "Quan sát lịch sử DEMO tại HH:MM dd/mm/yyyy (thời điểm do người dùng chọn)" và mã phiên
  DEMO nếu vừa tạo.

**DET-02/DET-06 response** (frontend `AnalyzeImageResult` / `DetectionWithContext`; minh họa):

```json
{
  "image": {
    "id": "128", "stationId": "3", "trapSessionId": "7", "source": "UPLOAD",
    "imageRef": "https://<backend>/api/v1/images/v1.<payload>.<signature>",
    "fileName": "V1 B01 20260906 01.jpg", "width": 1920, "height": 2560,
    "sizeBytes": 1157460, "contentType": "image/jpeg",
    "capturedAt": "2026-12-18T00:00:00Z", "capturedAtSource": "CLIENT",
    "syncedAt": null, "uploadedAt": "2026-12-18T00:05:12Z", "uploadedBy": "usr_farmer",
    "createdAt": "2026-12-18T00:05:13Z"
  },
  "detection": {
    "id": "128", "imageId": "128", "stationId": "3", "trapSessionId": "7",
    "modelName": "YOLO26n (v3)", "mode": "MODEL",
    "targetName": "Rầy chổng cánh", "scientificName": "Diaphorina citri",
    "boxes": [
      { "id": "901", "x": 0.0522, "y": 0.0783, "w": 0.0159, "h": 0.0158,
        "label": "Rầy chổng cánh", "confidence": 0.91, "source": "MODEL", "rejected": false }
    ],
    "count": 7, "rawCount": 7, "avgConfidence": 0.82, "processingMs": 845,
    "verification": "PENDING", "note": "",
    "verifiedCount": null, "modelVersion": "v3", "modelSha256": "eb51ae3a…",
    "confidenceThreshold": 0.25, "iouThreshold": 0.7, "imageSize": 640, "inferenceDevice": "cpu",
    "annotatedImageRef": "https://<backend>/api/v1/images/v1.<payload>.<signature>",
    "processedAt": "2026-12-18T00:05:13Z", "createdAt": "2026-12-18T00:05:13Z"
  },
  "duplicate": false
}
```

Ánh xạ: `boxes[].x = x1/width`, `y = y1/height`, `w = (x2-x1)/width`, `h = (y2-y1)/height`
(làm tròn 4 chữ số); `count` = số box không `rejected` (trước xác minh = `rawCount`);
`avgConfidence` = trung bình confidence box `MODEL` không `rejected` (0 nếu không có);
`processingMs` = `inference_ms` làm tròn; `mode` = `"MODEL"` (giá trị mới cho inference thật — D03;
**ADAPT** `DetectionMode`). Box `MANUAL` có `confidence: null` (**ADAPT** kiểu
`number | null`).

**DET-03 request** (`SaveDetectionPayload`): `{ imageId, detectionId, boxes: BoundingBox[],
verification: "VERIFIED" | "ADJUSTED" | "REJECTED", note: string ≤ 2000 }`. `detectionId` phải khớp
path, `imageId` phải khớp ảnh của detection (422 `DETECTION_MISMATCH`).

**`boxes[].source` là BẮT BUỘC (BE-10A FIX-01)** và chỉ nhận `"MODEL"` hoặc `"MANUAL"`; thiếu, `null`
hoặc giá trị khác → 422 `VALIDATION_ERROR` (không còn mặc định `MANUAL`).
- **Box `MODEL`:** phải có `id` của một box `MODEL` thuộc **chính** detection này, mỗi `id` tối đa một
  lần. Chỉ `rejected` được đổi: `x`, `y`, `w`, `h` phải trùng hình học đã lưu (dung sai làm tròn 4 chữ
  số mà API trả về), `confidence` và `label` (nếu gửi) phải trùng giá trị đã lưu (nhãn hiển thị
  "Rầy chổng cánh" được chấp nhận cho lớp mục tiêu). Vi phạm → 422 `INVALID_BOUNDING_BOX`.
- **Box `MANUAL`:** box mới (0 ≤ x, y; w, h > 0; x+w ≤ 1; y+h ≤ 1; `confidence` phải `null`;
  `label` trống hoặc là lớp mục tiêu); không được mang `id` của box `MODEL` → 422 `INVALID_BOUNDING_BOX`.
- Yêu cầu không hợp lệ không thay đổi gì (trạng thái detection, box, activity, cảnh báo, thông báo).

Backend tự suy ra trạng thái: có box `MODEL` bị loại hoặc có box thủ công → `ADJUSTED`, ngược lại
`VERIFIED`; trạng thái client gửi phải khớp (422 `VERIFICATION_MISMATCH`).
`REJECTED` bỏ qua box, `verifiedCount` = `null`. `verifiedCount` = số box không bị loại. Gửi lại y
hệt sau khi đã xác nhận → 200 `unchanged: true` (không tạo activity mới); quyết định khác → 409.
Response `SaveDetectionResult { record: MonitoringRecord | null, detection, alert: Alert | null,
unchanged }` — `record` = `null` khi `REJECTED` (**ADAPT**: mock trả placeholder rỗng). Từ BE-08,
alert engine chạy **trong cùng transaction** với xác nhận (DETECTION_WORKFLOW §9): `alert` là cảnh
báo vừa tạo hoặc vừa nâng mức từ quan sát này, `null` khi không có (dưới ngưỡng, không phải quan
sát mới nhất, `REJECTED`). Gửi lại y hệt → `unchanged: true` và trả lại cảnh báo đã gắn với
detection (không tạo trùng). Ngưỡng/cài đặt thiếu hoặc không hợp lệ → 503
`THRESHOLDS_NOT_CONFIGURED`/`SETTINGS_NOT_CONFIGURED` và **toàn bộ** xác nhận rollback (detection vẫn
`PENDING`).

`MonitoringRecord` (tính khi đọc, D07): `{ id = detectionId, stationId, farmId, plotId,
trapSessionId, imageId, detectionId, capturedAt, capturedAtSource (BE-10A.1), syncedAt = null, uploadedAt, trapCount, newCount |
null, riskLevel, verification, verifiedAt, createdAt }`.

Ngữ nghĩa monitoring (D07; chi tiết DETECTION_WORKFLOW §8):

- **Quan sát** = detection `VERIFIED` hoặc `ADJUSTED`. `PENDING` không bao giờ là quan sát (đếm riêng
  `pendingRecords`); `REJECTED` không bao giờ là quan sát.
- `trapCount` = `verifiedCount`. `newCount` = `trapCount − trapCount` của quan sát liền trước **trong
  cùng phiên bẫy** (thứ tự `capturedAt`, rồi id ảnh), tính trên toàn phiên trước khi lọc; quan sát
  đầu phiên = toàn bộ `trapCount` (baseline); số giảm → `null` (không suy ra số âm).
- Số hiện tại của trạm = quan sát mới nhất trong phiên `ACTIVE`; trạm không có quan sát → không có
  dữ liệu (khác 0): `stationsWithData`, `hasCurrentData`, điểm trend `null`.
- Ngày/tuần/tháng theo lịch Asia/Ho_Chi_Minh, tuần bắt đầu thứ Hai. Trend `metric=trap` = max trong
  kỳ, `metric=new` = tổng `newCount` đã biết; kỳ không có quan sát = `null`.
- `riskLevel` theo ngưỡng hiện tại (`alert_thresholds`); `thresholdsDemoDefault = true` khi còn ngưỡng
  DEMO_DEFAULT.

Error code thêm ở BE-07: `AI_DISABLED`, `UPLOAD_SIZE_REQUIRED`, `INVALID_IMAGE_SOURCE`,
`INVALID_CAPTURE_TIME`, `SAMPLE_NOT_FOUND`, `SAMPLE_UNAVAILABLE`, `IMAGE_ALREADY_PROCESSED`,
`DETECTION_NOT_FOUND`, `DETECTION_ALREADY_CONFIRMED`, `DETECTION_NOT_PENDING`, `DETECTION_MISMATCH`,
`VERIFICATION_MISMATCH`, `INVALID_BOUNDING_BOX`, `IMAGE_TOKEN_INVALID`, `IMAGE_TOKEN_EXPIRED`,
`IMAGE_NOT_FOUND`.

### 4.5. Alerts — BE-08 (IMPLEMENTED)

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|
| ALT-01 | GET | `/alerts` | Danh sách cảnh báo | đăng nhập | query `search` (mã, tiêu đề, mã trạm, vườn, người phụ trách), `farmId`, `plotId`, `stationId`, `level`, `status` (`OPEN` = chưa `RESOLVED`), `assigneeId`, `from`, `to` (theo `createdAt`, lịch VN) | 200 `AlertRow[]` (mở trước, mức cao trước, mới trước) | 422 `from > to` | `alertService.list` | IMPLEMENTED |
| ALT-02 | GET | `/alerts/counts` | Đếm theo trạng thái/mức | đăng nhập | query `farmId` | 200 `AlertCounts` | — | `alertService.counts` | IMPLEMENTED |
| ALT-03 | GET | `/alerts/{id}` | Chi tiết + bằng chứng (record, detection, ảnh ký ngắn hạn, quan sát của trạm từ 14 ngày trước tới 3 ngày sau khi phát sinh) + nhật ký + diễn biến | đăng nhập | — | 200 `AlertDetailBundle` | 404 `ALERT_NOT_FOUND` | `alertService.get` | IMPLEMENTED |
| ALT-04 | POST | `/alerts/{id}/acknowledge` | Tiếp nhận | `alert:manage` | — | 200 `Alert` | 422 `INVALID_STATUS_TRANSITION` (không phải `NEW`) | `acknowledge` | IMPLEMENTED |
| ALT-05 | POST | `/alerts/{id}/assign` | Giao người phụ trách | `alert:assign` | `{userId}` (id tài khoản demo) | 200 `Alert` | 422 `INVALID_ASSIGNEE` | `assign` | IMPLEMENTED |
| ALT-06 | POST | `/alerts/{id}/status` | Đổi trạng thái | `alert:manage` | `{status, note?}` | 200 `Alert` | 422 `INVALID_STATUS_TRANSITION`, `RESOLUTION_NOTE_REQUIRED` | `updateStatus` | IMPLEMENTED |
| ALT-07 | POST | `/alerts/{id}/notes` | Ghi chú | `alert:manage` | `{note}` (1..2000, trim) | 200 `Alert` | 422 | `addNote` | IMPLEMENTED |
| ALT-08 | POST | `/alerts/{id}/attachments` | Đính kèm ảnh | `alert:manage` | multipart `file` (JPEG/PNG theo nội dung, ≤ `MAX_UPLOAD_SIZE_MB`, ≤ kích thước pixel tối đa) | 200 `Alert` | 411/413/415/422; 409 `ATTACHMENT_LIMIT_REACHED` (6) | `addAttachment` | IMPLEMENTED (**ADAPT**: multipart thay `{name, dataUrl}`) |

`Alert` response = frontend `Alert`, với `farmId`/`plotId` suy ra từ trạm, `recordId = detectionId`,
`history` từ `alert_events` (cũ → mới; `byUserId = null` cho hệ thống), `journalIds` từ
`journals.alert_id`, `attachments[]` = `{ id, name, url, dataUrl, uploadedBy, uploadedAt, … }` —
`url` = `dataUrl` = URL ký ngắn hạn qua IMG-01 (**ADAPT**: không phải data URL; không lưu lại).

Vòng đời (giống mock): `NEW → ACKNOWLEDGED → IN_PROGRESS → RESOLVED`, cho phép nhảy tiến; không lùi,
không chuyển sang chính trạng thái hiện tại; `RESOLVED` bắt buộc ghi chú; mở lại
`RESOLVED → IN_PROGRESS` chỉ khi trạm **không** có cảnh báo mở khác (một cảnh báo mở mỗi trạm). Hành
động đầu tiên tự gán người phụ trách = người thao tác nếu chưa có. Mỗi hành động ghi `alert_events`
(`ACKNOWLEDGED`, `ASSIGNED`, `STATUS_CHANGED`, `NOTE`, `ATTACHMENT`, `JOURNAL_LINKED`) và activity
`ALERT`; giao việc và đóng cảnh báo tạo thông báo. Thao tác trên cảnh báo đánh dấu đã đọc các thông
báo của cảnh báo đó cho người thao tác. Cảnh báo không bị xóa. Nội dung hướng dẫn chỉ là kiểm tra
thực địa (theo văn bản của frontend) — không nêu tên thuốc, liều lượng hay chỉ định phun. Quy tắc
phát sinh: DETECTION_WORKFLOW §9.

### 4.6. Journals — BE-08 (IMPLEMENTED)

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|
| JRN-01 | GET | `/journals` | Danh sách | đăng nhập | query `search`, `farmId`, `plotId`, `stationId`, `type`, `alertId`, `from`, `to` (theo `performedAt`) | 200 `FarmJournal[]` (mới trước) | 422 | `journalService.list` | IMPLEMENTED |
| JRN-02 | GET | `/journals/{id}` | Chi tiết | đăng nhập | — | 200 `FarmJournal` | 404 `JOURNAL_NOT_FOUND` | `journalService.get` | IMPLEMENTED |
| JRN-03 | POST | `/journals` | Tạo; `TRAP_REPLACEMENT` đóng phiên hiện hành và mở phiên mới tại `performedAt` (cùng logic TRAP-01) | `journal:write` | `JournalInput` với `attachments: []` | 201 `FarmJournal` (`code = NK-<id>`) | 422 lô/trạm/cảnh báo không thuộc vườn (`errors.<field>`); 422 `TRAP_REPLACEMENT` thiếu trạm, `INVALID_TRAP_SESSION_TIME`; 409 `TRAP_SESSION_CONFLICT` | `journalService.create` | IMPLEMENTED |
| JRN-04 | PUT | `/journals/{id}` | Sửa | `journal:write` | `JournalInput` với `attachments: []` | 200 `FarmJournal` | 422 `JOURNAL_TYPE_LOCKED` (đổi loại sang/khỏi `TRAP_REPLACEMENT`, hoặc đổi vườn/trạm/thời điểm của nhật ký thay bẫy) | `journalService.update` | IMPLEMENTED |
| JRN-05 | DELETE | `/journals/{id}` | Xóa (ảnh đính kèm xóa theo; nhật ký thay bẫy chưa có ảnh → hoàn tác: xóa phiên mới, mở lại phiên trước) | `journal:delete` | — | 204 | 409 `TRAP_SESSION_HAS_IMAGES`, `TRAP_SESSION_CONFLICT` | `journalService.remove` | IMPLEMENTED |
| JRN-06 | POST | `/journals/{id}/attachments` | Thêm ảnh | `journal:write` | multipart `file` (như ALT-08) | 201 `Attachment` | 411/413/415/422; 409 `ATTACHMENT_LIMIT_REACHED` (6) | (mới, **ADAPT**: frontend đang gửi data URL trong `JournalInput`) | IMPLEMENTED |
| JRN-07 | DELETE | `/journals/{id}/attachments/{attachmentId}` | Xóa ảnh (xóa object MinIO sau commit) | `journal:write` | — | 204 | 404 `ATTACHMENT_NOT_FOUND` | (mới, **ADAPT**) | IMPLEMENTED |

Liên kết cảnh báo (`alertId`) ghi sự kiện `JOURNAL_LINKED` vào cảnh báo. `createdBy` = tài khoản
thao tác (không nhận từ client). Mọi thao tác ghi activity `JOURNAL`. JRN-07 dùng `journal:write`
(không phải `journal:delete` như thiết kế BE-05): xóa một ảnh là sửa nhật ký, giống mock (sửa danh
sách ảnh qua `update`).

### 4.7. Reports — BE-08 (IMPLEMENTED)

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|
| RPT-01 | GET | `/reports` | Báo cáo đã lưu | đăng nhập | — | 200 `Report[]` (mới trước) | — | `reportService.list` | IMPLEMENTED |
| RPT-02 | POST | `/reports` | Tính, lưu metadata và tệp CSV | `report:export` | `ReportParams` | 201 `ReportData` (`code = BC-<id>`) | 422 khoảng ngày/phạm vi; 503 `STORAGE_*` | `reportService.generate` | IMPLEMENTED |
| RPT-03 | POST | `/reports/preview` | Xem trước (không lưu, `code = XEM-TRUOC`) | đăng nhập | `ReportParams` | 200 `ReportData` | 422 | `reportService.preview` | IMPLEMENTED |
| RPT-04 | GET | `/reports/{id}` | Mở báo cáo đã lưu (tính lại từ dữ liệu hiện tại, như mock) | đăng nhập | — | 200 `ReportData` | 404 `REPORT_NOT_FOUND` | `reportService.getData` | IMPLEMENTED |
| RPT-05 | DELETE | `/reports/{id}` | Xóa metadata + tệp CSV | `report:export` | — | 204 | 404 | `reportService.remove` | IMPLEMENTED |
| RPT-06 | GET | `/reports/{id}/download` | Tải tệp CSV đã lưu lúc tạo | đăng nhập (header `Authorization`) | — | 200 `text/csv; charset=utf-8` (UTF-8 BOM), `Content-Disposition: attachment; filename="<ASCII>"; filename*=UTF-8''<tên tiếng Việt>`, `Cache-Control: private, no-store`, `nosniff`. CORS expose `Content-Disposition` và `X-Request-ID` cho origin trong `CORS_ALLOWED_ORIGINS` (BE-10A FIX-02; không wildcard) | 404 `REPORT_NOT_FOUND`, `REPORT_FILE_NOT_FOUND`; 503 `STORAGE_*` | (mới, tùy chọn) | IMPLEMENTED |

`ReportParams`: `{ type: OVERVIEW | PEST_MONITORING | STATION_ACTIVITY | ALERTS | JOURNALS, from,
to (YYYY-MM-DD, lịch VN, tối đa 2 năm), farmId?, plotId?, stationId? }` — phạm vi phải nhất quán
(lô thuộc vườn, trạm thuộc lô/vườn). `ReportData` tính từ dữ liệu thật theo công thức của mock
(`reportService.ts`) và ngữ nghĩa BE-07 (DETECTION_WORKFLOW §8.1: chỉ quan sát `VERIFIED`/`ADJUSTED`,
không cộng dồn ảnh trong phiên); số liệu thiết bị không có (pin, tín hiệu, đồng bộ) hiển thị "—",
không bịa. `insights` là câu mô tả số liệu, không khuyến nghị thuốc BVTV. Field mới: `disclaimer`
(cách đếm + ngưỡng DEMO_DEFAULT chưa được kiểm chứng khoa học) và `report.file`
(`fileName`, `contentType`, `downloadPath`).

Định dạng tệp: **CSV** (thư viện chuẩn, UTF-8 có BOM để Excel đọc đúng tiếng Việt) — frontend hiện
xuất CSV và in/PDF phía trình duyệt; backend không thêm dependency PDF/XLSX (D07: định dạng frontend
hỗ trợ). Tệp gồm tiêu đề, mã, loại, phạm vi, kỳ, thời điểm tạo (giờ VN), người tạo, chỉ số, bảng,
nhận xét, cách tính và lưu ý; ô bắt đầu bằng `= + - @` được thoát (chống CSV injection). Lưu trong
bucket private `MINIO_BUCKET_REPORTS`, key `reports/<id>/<code>.csv` suy ra từ bản ghi (không thêm
cột). Upload trong transaction trước commit; commit lỗi → xóa object (best-effort, log key). Tải
xuống trả đúng tệp đã tạo (ảnh chụp tại thời điểm tạo), còn RPT-04 tính lại.

### 4.8. Settings & notifications — BE-08 (IMPLEMENTED)

| ID | Method | Path | Mục đích | Quyền | Input | Success | Lỗi riêng | FE service | Status |
|---|---|---|---|---|---|---|---|---|---|
| SET-01 | GET | `/settings` | Toàn bộ cài đặt (không có secret, endpoint hay đường dẫn nội bộ) | đăng nhập | — | 200 `AppSettings` (+ `thresholdsDemoDefault`, `updatedBy`, `demoHistoricalObservations` — chỉ đọc, phản ánh cờ máy chủ, BE-10A.1) | 503 `THRESHOLDS_NOT_CONFIGURED`, `SETTINGS_NOT_CONFIGURED` nếu chưa seed (`scripts.seed_demo`) | `settingsService.get` | IMPLEMENTED |
| SET-02 | PUT | `/settings/thresholds` | Ngưỡng cảnh báo (cập nhật nguyên tử cả 3 mức `NORMAL`/`WATCH`/`CRITICAL`, 27/12/2026; dòng `WARNING` cũ bị xóa) | `settings:thresholds` (ADMIN) | `{thresholds: AlertThreshold[3]}` | 200 `AppSettings` | 422 `INVALID_THRESHOLDS` (thiếu/trùng mức, gửi `WARNING`, số âm, `NORMAL ≠ 0`, không tăng dần) | `updateThresholds` | IMPLEMENTED |
| SET-03 | PUT | `/settings/notifications` | Tùy chọn thông báo (`minAlertLevel` ∈ `WATCH`/`CRITICAL`, `inApp`, cờ email/SMS mô phỏng) | `settings:thresholds` (ADMIN, D02) | `NotificationSettings` | 200 `AppSettings` | 422 (`minAlertLevel` khác `WATCH`/`CRITICAL`) | `updateNotifications` | IMPLEMENTED (**ADAPT**: mock cho mọi người dùng) |
| SET-04 | PUT | `/settings/schedule` | Lịch giám sát mặc định | `settings:schedule` (ADMIN) | `MonitoringScheduleSettings` (≥ 1 giờ chụp `HH:mm`, không trùng) | 200 `AppSettings` | 422 | `updateSchedule` | IMPLEMENTED |
| SET-05 | GET | `/settings/storage` | Dung lượng LocalStorage mock | — | — | — | — | `getStorageInfo` | REMOVED_FROM_DEMO (route không đăng ký) |
| — | — | (reset demo) | Khôi phục dữ liệu mock | — | — | — | — | `resetDemoData` | REMOVED_FROM_DEMO (HTTP adapter của frontend đã trả 501 cục bộ) |
| NTF-01 | GET | `/notifications` | 50 thông báo mới nhất; `read` theo tài khoản đang đăng nhập | đăng nhập | — | 200 `Notification[]` | — | `notificationService.list` | IMPLEMENTED |
| NTF-02 | POST | `/notifications/{id}/read` | Đánh dấu đã đọc cho tài khoản hiện tại (idempotent, OD-09) | đăng nhập | — | 204 | 404 `NOTIFICATION_NOT_FOUND` | `markRead` | IMPLEMENTED |
| NTF-03 | POST | `/notifications/read-all` | Đọc tất cả (chỉ tài khoản hiện tại) | đăng nhập | — | 204 | — | `markAllRead` | IMPLEMENTED |
| NTF-04 | GET | `/notifications/unread-count` | Số chưa đọc của tài khoản hiện tại | đăng nhập | — | 200 `{unread}` | — | (mới, tùy chọn) | IMPLEMENTED |

Đổi ngưỡng **không** ghi lại dữ liệu cũ, không phân loại lại, không tự đóng cảnh báo: mức rủi ro của
quan sát tính theo ngưỡng hiện hành khi đọc; cảnh báo đã phát sinh giữ snapshot
(`level`, `pestCount`, `thresholdMinCount`, `thresholdLabel`). Lịch chụp chung (SET-04) và lịch riêng
của trạm (STA-07) chỉ là cấu hình mong muốn — **không** gửi xuống ESP32, không có xác nhận từ thiết
bị. Thông báo sinh từ sự kiện thật (cảnh báo tạo, nâng mức, giao việc, đóng) khi `inApp = true`;
người nhận là mọi tài khoản demo (không có danh sách người nhận); trạng thái đọc lưu trong
`notification_reads` theo `actor_id` lấy từ phiên đăng nhập (không nhận actorId từ client).
`emailSimulated`/`smsSimulated` chỉ là tùy chọn được lưu — demo không gửi email/SMS. Cài đặt đổi ghi
activity `SYSTEM`. Không có quản lý người dùng, đổi mật khẩu, phân quyền động hay reset dữ liệu.

### 4.9. Image access

| ID | Method | Path | Mục đích | Status |
|---|---|---|---|---|
| IMG-01 | GET | `/images/{token}` | Proxy ảnh với token ký ngắn hạn (OD-10, D03). Không cần header `Authorization` (thẻ `<img>`); token = `v1.<payload>.<HMAC-SHA256>` ký bằng `IMAGE_URL_SECRET`, hết hạn sau `IMAGE_URL_TTL_SECONDS` (mặc định 900 s), chỉ cho ảnh gốc (`trap-images/`, `samples/`), ảnh annotated (`annotated/`) và ảnh đính kèm
(`attachments/`, phạm vi token riêng `a` — BE-08; luôn `Content-Disposition: inline` với
`image/jpeg`/`image/png` đã kiểm tra nội dung); không bao giờ cho tệp báo cáo (RPT-06 cần đăng
nhập). 200 stream ảnh (`Cache-Control: private, max-age=<còn lại>`, `nosniff`, `no-referrer`); 403 `IMAGE_TOKEN_INVALID`/`IMAGE_TOKEN_EXPIRED`; 404 `IMAGE_NOT_FOUND`; 422 token quá dài. Token được che trong log. | IMPLEMENTED (BE-07; ảnh đính kèm BE-08) |

## 5. Thứ tự triển khai đề xuất

1. **BE-06 (IMPLEMENTED, ACCEPTED):** AUTH-01..03, USR-01/02, ROLE-01 (`CurrentUser`, permission
   dependency); REG-01, FARM-*, PLOT-*, STA-01..07, STA-10, TRAP-01/02; seed demo tường minh
   (`uv run python -m scripts.seed_demo`: vùng, vườn, lô, trạm, cấu hình, phiên bẫy, cài đặt,
   ngưỡng DEMO_DEFAULT 0/3/5/7 — OD-05, OD-08).
2. **BE-07 (IMPLEMENTED, ACCEPTED):** DET-01..06, STA-09, MON-01..06, IMG-01; tích hợp engine
   vào lifespan, `python-multipart`, ảnh qua proxy token ký ngắn hạn (OD-10, D03), lệnh nhập ảnh mẫu
   `uv run python -m scripts.import_sample_images` (D04).
3. **BE-08 (IMPLEMENTED, IN_REVIEW):** alert engine trong DET-03, ALT-01..08, JRN-01..07,
   STA-11..13, RPT-01..06, SET-01..04, NTF-01..04, `latestRecord`/`latestImage`; không migration.
4. **BE-09 (IN_REVIEW):** frontend chuyển sang `VITE_API_MODE=http` và thực hiện các thay đổi ADAPT. Frontend gọi 73 phương thức
   tới endpoint thật, gồm TRAP-01/02, JRN-06/07, RPT-06, NTF-04; 11 phương thức hoãn bị ẩn. Kiểm thử trình duyệt 13/13 và
   hợp đồng API 66/66 trên stack kiểm thử với model thật. **Không đổi API, mã nguồn backend hay migration.**
   Hai ghi nhận cho PO ở BE-09 (CORS chưa expose `Content-Disposition`; `source` mặc định `MANUAL`) đã xử lý ở BE-10A.
5. **BE-10A (IN_REVIEW):** sửa lỗi đóng tích hợp, **không migration, không endpoint mới**:
   - FIX-01: `boxes[].source` bắt buộc; box `MODEL` bất biến (tọa độ/confidence/nhãn), thuộc đúng detection,
     không trùng; box `MANUAL` không dùng `id` box model (xem DET-03).
   - FIX-02: CORS `expose_headers` = `X-Request-ID`, `Content-Disposition` (RPT-06).
   - JRN-03 `TRAP_REPLACEMENT`: không đổi hợp đồng (`performedAt` bắt buộc). Frontend gửi thời điểm bấm Lưu theo
     **đồng hồ trình duyệt**; backend kiểm tra thời điểm sau bắt đầu phiên và sau ảnh mới nhất (422 `INVALID_TRAP_SESSION_TIME`).
6. **BE-10A.1 (IN_REVIEW):** quan sát lịch sử DEMO. Migration `951482655c72` (cột `trap_sessions.origin`,
   giá trị `DEMO_OBSERVATION`, hai unique index một phần). Cấu hình `DEMO_HISTORICAL_OBSERVATIONS_ENABLED` (mặc định
   `false`, bị từ chối khi `APP_ENV=production`). Bổ sung trường (tương thích ngược, không endpoint mới):
   DET-02 `trapSession`; `TrapSession.origin` (`FIELD`/`DEMO_HISTORICAL`); `MonitoringRecord.capturedAtSource`;
   `AppSettings.demoHistoricalObservations`; `CaptureTimeSource` thêm `DEMO_OBSERVATION`. Báo cáo có ghi chú khi kỳ
   chứa quan sát lịch sử DEMO. Phiên DEMO luôn `CLOSED`, không phát sinh cảnh báo, không được mở lại khi hoàn tác
   phiên bẫy (TRAP).
