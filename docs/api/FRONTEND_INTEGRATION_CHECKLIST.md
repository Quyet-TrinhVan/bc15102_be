# Frontend Integration Checklist (BE-08 → BE-09)

> **Trạng thái:** BE-09 (IN_REVIEW) — **tích hợp đã thực hiện và kiểm chứng**, xem mục 6. Bảng ở mục 2–5
> là đầu vào lúc BE-08 kết thúc (audit chỉ đọc), giữ nguyên để truy vết. Kết quả BE-09: 84 phương
> thức (78 + 6 mới), 73 INTEGRATED_VERIFIED, 11 DEFERRED (ẩn khỏi UI), 0 blocker; kiểm thử trình
> duyệt thật 13/13 và hợp đồng API 66/66 trên stack `agriguard-test` có model thật.
>
> Endpoint ID theo [API_SPECIFICATION.md](API_SPECIFICATION.md); mã ADAPT `FD-xx` theo
> [FRONTEND_BACKEND_MAPPING.md](FRONTEND_BACKEND_MAPPING.md).

## 1. Phân loại

| Trạng thái | Ý nghĩa |
|---|---|
| **READY** | Endpoint đã triển khai, path/method/body khớp HTTP adapter hiện tại; frontend dùng được không cần sửa code gọi (có thể cần hiển thị thêm field mới — không bắt buộc) |
| **FRONTEND_ADAPTATION_REQUIRED** | Backend đã sẵn sàng nhưng frontend phải sửa (multipart, field `null`, quyền, quy tắc mới) |
| **DEFERRED** | Không hỗ trợ trong demo (REMOVED_FROM_DEMO theo PO D03, hoặc DEFERRED theo OD-04); route không đăng ký → 404; frontend phải ẩn chức năng |
| **BACKEND_BLOCKER** | Frontend cần nhưng backend chưa có — **không còn mục nào** sau BE-08 |

Quy ước chung (mọi dòng): base `VITE_API_BASE_URL=https://<host>/api/v1`; header
`Authorization: Bearer <accessToken>` (trừ login); body JSON camelCase, id là chuỗi số; danh sách là
JSON array thô; DELETE → 204. Lỗi: `detail` + `errors`, frontend map HTTP status → `ApiErrorCode`
(`httpClient.ts`: 401 → `UNAUTHORIZED`, 403, 404, 409, 400/422 → `VALIDATION`) — `authService.me()`
dựa vào mã map từ status 401 nên **không** cần sửa dù backend trả `error.code =
AUTHENTICATION_REQUIRED`/`SESSION_INVALID`.

Viết tắt bằng chứng kiểm thử (mọi file đều REAL trừ khi ghi MOCKED):

| Mã | File | Loại |
|---|---|---|
| U-BIZ | `tests/unit/test_business_units.py` | unit (logic thuần) |
| M-AUTH | `tests/integration/test_auth_api_mocked.py` | MOCKED |
| R-MD | `tests/integration/test_master_data_api_real.py` | REAL PostgreSQL |
| H-MD | `tests/e2e/test_master_data_http_real.py` | REAL HTTP (uvicorn) |
| R-DET | `tests/integration/test_detection_api_real.py` | REAL PostgreSQL + MinIO + model |
| F-DET | `tests/integration/test_detection_faults_real.py` | REAL PostgreSQL + MinIO, detector giả |
| H-DET | `tests/e2e/test_detection_http_real.py` | REAL HTTP + model |
| R-BIZ | `tests/integration/test_business_api_real.py` | REAL PostgreSQL + MinIO, detector giả (số box điều khiển được) |
| H-BIZ | `tests/e2e/test_business_http_real.py` | REAL HTTP + model thật (luồng nghiệp vụ đầy đủ) |
| DOCKER | `tests/e2e/test_docker_stack.py` | REAL Docker container |

## 2. Checklist theo service

Cột "Nguồn": file mock `src/services/mock/<service>.ts` (hành vi) và adapter
`src/services/api/index.ts` (path/method).

### 2.1. `authService` — `mock/authService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `login` | AUTH-01 `/auth/login` | POST | `LoginPayload` (`identifier`, `password`, `remember?`) | `AuthSession` (không `refreshToken`) | công khai | Kiểm tra mật khẩu trong `demoAccounts.ts` | **FRONTEND_ADAPTATION_REQUIRED**: bỏ mật khẩu hardcode `demoAccounts.ts` (OD-01), không dùng `refreshToken` (FD-15); 429 `TOO_MANY_LOGIN_ATTEMPTS` hiển thị `detail` | IMPLEMENTED | M-AUTH, H-MD, H-BIZ |
| `logout` | AUTH-03 `/auth/logout` | POST | — | 204 | đăng nhập | Xóa phiên | — | READY | M-AUTH, H-BIZ |
| `me` | AUTH-02 `/auth/me` | GET | — | `AuthSession` | đăng nhập | Đọc phiên LocalStorage | — (401 → xóa token; backend restart làm mất phiên in-memory → đăng nhập lại) | READY | M-AUTH, H-MD |
| `forgotPassword` | — | — | — | — | — | Giả lập gửi mã | Ẩn trang `/forgot-password` | DEFERRED (REMOVED_FROM_DEMO, D03) | route không đăng ký |
| `resetPassword` | — | — | — | — | — | Giả lập | Ẩn | DEFERRED (REMOVED_FROM_DEMO) | — |
| `changePassword` | — | — | — | — | — | Giả lập | Ẩn form đổi mật khẩu | DEFERRED (REMOVED_FROM_DEMO) | — |
| `updateProfile` | — | — | — | — | — | Sửa hồ sơ local | Trang hồ sơ chỉ đọc | DEFERRED (REMOVED_FROM_DEMO) | — |

### 2.2. `userService` — `mock/userService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | USR-01 `/users` | GET | — | `User[]` (3 tài khoản demo) | đăng nhập | Danh sách user seed | — (dùng cho chọn người phụ trách ALT-05: id `usr_*`) | READY | R-MD, H-MD |
| `get` | USR-02 `/users/{id}` | GET | — | `User` | đăng nhập | — | — | READY | R-MD |
| `listRoles` | ROLE-01 `/roles` | GET | — | `Role[]` (tĩnh) | đăng nhập | `DEFAULT_ROLES` | — | READY | R-MD |
| `create` | — | — | — | — | — | CRUD local | Ẩn (không ai có `users:manage`) | DEFERRED (REMOVED_FROM_DEMO) | — |
| `update` | — | — | — | — | — | CRUD local | Ẩn | DEFERRED (REMOVED_FROM_DEMO) | — |
| `remove` | — | — | — | — | — | CRUD local | Ẩn | DEFERRED (REMOVED_FROM_DEMO) | — |
| `updateRolePermissions` | — | — | — | — | — | Sửa ma trận local | Ẩn (ma trận tĩnh) | DEFERRED (REMOVED_FROM_DEMO) | — |

### 2.3. `farmService` — `mock/farmService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `listRegions` | REG-01 `/regions` | GET | — | `Region[]` | đăng nhập | Seed | — | READY | R-MD |
| `list` | FARM-01 `/farms` | GET | `FarmFilter` | `FarmSummary[]` (`openAlerts` thật từ BE-08) | đăng nhập | Tính local | — | READY | R-MD, R-BIZ |
| `get` | FARM-02 `/farms/{id}` | GET | — | `FarmSummary` | đăng nhập | — | — | READY | R-MD |
| `create` | FARM-03 `/farms` | POST | `FarmInput` (+ `regionId?`) | 201 `Farm` | `farm:write` (ADMIN) | Tạo local | — (FARMER không có quyền: nút tự ẩn theo `role.permissions`) | READY | R-MD, R-BIZ |
| `update` | FARM-04 `/farms/{id}` | PUT | `FarmInput` | `Farm` | `farm:write` | — | — | READY | R-MD |
| `updateImage` | FARM-05 `/farms/{id}/image` | PATCH | `{imageRef}` | `Farm` | `farm:write` | Nhận data URL hoặc `illustration:` | **FRONTEND_ADAPTATION_REQUIRED**: chỉ `illustration:<variant>`; ẩn tải ảnh lên (FD-21, OD-07) | IMPLEMENTED | R-MD |
| `remove` | FARM-06 `/farms/{id}` | DELETE | — | 204 | `farm:delete` | — | 409 `FARM_IN_USE` → hiển thị `detail` | READY | R-MD |

### 2.4. `plotService` — `mock/plotService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | PLOT-01 `/plots?farmId=` | GET | `farmId?` | `Plot[]` | đăng nhập | — | — | READY | R-MD |
| `get` | PLOT-02 `/plots/{id}` | GET | — | `Plot` | đăng nhập | — | — | READY | R-MD |
| `create` | PLOT-03 `/plots` | POST | `PlotInput` | 201 `Plot` | `farm:write` | — | — | READY | R-MD |
| `update` | PLOT-04 `/plots/{id}` | PUT | `PlotInput` | `Plot` | `farm:write` | — | — | READY | R-MD |
| `remove` | PLOT-05 `/plots/{id}` | DELETE | — | 204 | `farm:delete` | — | 409 `PLOT_IN_USE` | READY | R-MD |

### 2.5. `stationService` — `mock/stationService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | STA-01 `/stations` | GET | `StationFilter` | `StationSnapshot[]` | đăng nhập | Telemetry giả, `latestRecord` từ seed | **FRONTEND_ADAPTATION_REQUIRED**: telemetry `null` → "—" (FD-31); `latestRecord`/`latestImage` có thể `null`; field mới `hasCurrentData` (FD-45) | IMPLEMENTED (BE-08 điền `latestRecord`/`latestImage`) | R-BIZ, dev smoke |
| `get` | STA-02 `/stations/{id}` | GET | — | `StationSnapshot` | đăng nhập | như trên | như trên | IMPLEMENTED | R-BIZ, H-BIZ |
| `create` | STA-03 `/stations` | POST | `StationInput` | 201 `Station` | `station:write` | Mặc định `ONLINE`, tạo bảo trì "Lắp đặt" | **FRONTEND_ADAPTATION_REQUIRED**: mặc định `OFFLINE`, bỏ `ONLINE` (422 `DEVICE_STATUS_NOT_MANUAL`, FD-32); không có bảo trì tự tạo (FD-36) | IMPLEMENTED | R-MD, H-MD |
| `update` | STA-04 `/stations/{id}` | PUT | `StationInput` | `Station` | `station:write` | — | như `create` (FD-32) | IMPLEMENTED | R-MD |
| `remove` | STA-05 `/stations/{id}` | DELETE | — | 204 | `station:write` | — | 409 `STATION_HAS_HISTORY` | READY | R-MD |
| `getConfiguration` | STA-06 | GET | — | `StationConfiguration` | đăng nhập | — | — | READY | R-MD |
| `updateConfiguration` | STA-07 | PUT | `StationConfigInput` | `StationConfiguration` | `station:write` (TECHNICIAN/ADMIN — lịch chụp riêng của trạm, D02) | Giả lập đồng bộ | — (không có xác nhận từ thiết bị, OD-04) | READY | R-MD, R-BIZ |
| `sync` | STA-08 `/stations/{id}/sync` | POST | — | `SyncResult` | `station:sync` | Giả lập telemetry, ảnh mới | Ẩn nút "Đồng bộ" (route không đăng ký → 404) | DEFERRED (OD-04, D09: không đồng bộ thiết bị vật lý) | — |
| `listImages` | STA-09 | GET | `trapSessionId?`, `from?`, `to?`, `limit?` | `CaptureImage[]` | đăng nhập | Ảnh SVG | **FRONTEND_ADAPTATION_REQUIRED**: `imageRef` là URL ký ngắn hạn (không lưu); `syncedAt` `null` (FD-42) | IMPLEMENTED | R-DET, H-DET |
| `listTrapSessions` | STA-10 | GET | — | `TrapSessionSummary[]` | đăng nhập | — | — | READY | R-MD, R-DET |
| `listMaintenance` | STA-11 `/stations/{id}/maintenance` | GET | — | `MaintenanceRecord[]` | đăng nhập | — | — | READY (BE-08) | R-BIZ |
| `addMaintenance` | STA-12 `/stations/{stationId}/maintenance` | POST | `MaintenanceInput` (`stationId` phải khớp path) | 201 `MaintenanceRecord` | `maintenance:write` (TECHNICIAN/ADMIN) | Đổi trạng thái trạm | — (backend **không** đổi `deviceStatus`/pin/`lastSyncAt`; FARMER → 403, nút tự ẩn) | READY (BE-08) | R-BIZ |
| `removeMaintenance` | STA-13 `/maintenance/{id}` | DELETE | — | 204 | `maintenance:write` | — | — | READY (BE-08) | R-BIZ |

### 2.6. `detectionService` — `mock/detectionService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `listSamples` | DET-01 | GET | — | `SampleImage[]` | đăng nhập | Ảnh SVG kèm `expectedCount` | **FRONTEND_ADAPTATION_REQUIRED**: `key` = `sampleId`; `stationId`/`expectedCount` `null` (FD-39) | IMPLEMENTED | R-DET, H-DET |
| `analyze` | DET-02 | POST | **multipart** `file` hoặc `sampleId` + `stationId` + `capturedAt?` | 201/200 `AnalyzeImageResult` | `detection:run` | JSON data URL, đếm giả | **FRONTEND_ADAPTATION_REQUIRED**: gửi `FormData` (không đặt `Content-Type: application/json` — `httpClient.ts` hiện luôn JSON) (FD-05, FD-40, FD-46) | IMPLEMENTED | R-DET, H-DET, H-BIZ, DOCKER |
| `save` | DET-03 `/detections/{id}/confirm` | POST | `SaveDetectionPayload` | `SaveDetectionResult` (`alert` **thật** từ BE-08) | `detection:verify` | Tạo cảnh báo local | **FRONTEND_ADAPTATION_REQUIRED**: box thủ công `confidence: null`, không gửi `id` (FD-44); `verification` phải khớp thay đổi box; xử lý `unchanged`, 503 `THRESHOLDS_NOT_CONFIGURED` (FD-43) | IMPLEMENTED | R-DET, R-BIZ, H-BIZ |
| `discard` | DET-04 | DELETE | — | 204 | `detection:run` | — | — | READY | R-DET, F-DET |
| `list` | DET-05 `/detections` | GET | filter + `limit` | `LatestDetectionItem[]` | đăng nhập | Gồm cả nháp | **FRONTEND_ADAPTATION_REQUIRED**: mặc định không gồm `PENDING` (FD-41) | IMPLEMENTED | R-DET |
| `get` | DET-06 | GET | — | `DetectionWithContext` | đăng nhập | — | — | READY | R-DET |

### 2.7. `monitoringService` — `mock/monitoringService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `getDashboardMetrics` | MON-01 `/monitoring/summary` | GET | `farmId?` | `DashboardMetrics` (+ `stationsWithData`; `openAlerts`/`newAlerts`/`stationsWithAlert` thật từ BE-08) | đăng nhập | Tính local | — (field mới là tùy chọn) | READY | R-BIZ, H-BIZ, DOCKER |
| `getTrend` | MON-02 | GET | `TrendQuery` | `TrendData` (+ `thresholdsDemoDefault`) | đăng nhập | — | — | READY | R-DET, H-DET |
| `listRecords` | MON-03 | GET | `MonitoringFilter` | `MonitoringRow[]` | đăng nhập | `newCount` luôn số | **FRONTEND_ADAPTATION_REQUIRED**: `newCount` có thể `null` (FD-27), `syncedAt` `null` (FD-42) | IMPLEMENTED | R-DET, H-DET |
| `getStats` | MON-04 | GET | `MonitoringFilter` | `MonitoringStats` | đăng nhập | — | — | READY | R-DET |
| `comparePlots` | MON-05 | GET | `MonitoringFilter` | `PlotComparisonItem[]` (+ `observationCount`, `hasCurrentData`) | đăng nhập | — | — | READY | R-DET |
| `listActivities` | MON-06 `/activities` | GET | `farmId?`, `limit?` | `Activity[]` (thêm hoạt động cảnh báo/nhật ký/bảo trì/báo cáo/cài đặt) | đăng nhập | — | — | READY | R-BIZ, H-BIZ |

### 2.8. `alertService` — `mock/alertService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | ALT-01 `/alerts` | GET | `AlertFilter` (`search`, `farmId`, `stationId`, `level`, `status`/`OPEN`, `assigneeId`, `from`, `to`) | `AlertRow[]` | đăng nhập | Lọc local | — | READY (BE-08) | R-BIZ, H-BIZ |
| `counts` | ALT-02 `/alerts/counts` | GET | `farmId?` | `AlertCounts` | đăng nhập | — | — | READY (BE-08) | R-BIZ |
| `get` | ALT-03 `/alerts/{id}` | GET | — | `AlertDetailBundle` (record, detection, ảnh ký, `recentRecords`, `journals`, `history`) | đăng nhập | — | — (`attachments[].url` = `dataUrl` = URL ký ngắn hạn, dùng trực tiếp trong `<img>`) | READY (BE-08) | R-BIZ, H-BIZ |
| `acknowledge` | ALT-04 | POST | — | `Alert` | `alert:manage` | `NEW → ACKNOWLEDGED` | — (lặp lại → 422 `INVALID_STATUS_TRANSITION`) | READY (BE-08) | R-BIZ, H-BIZ |
| `assign` | ALT-05 | POST | `{userId}` (id tài khoản demo `usr_*`) | `Alert` | `alert:assign` (ADMIN/TECHNICIAN) | Gán bất kỳ | — (FARMER → 403; user lạ → 422 `INVALID_ASSIGNEE`) | READY (BE-08) | R-BIZ, H-BIZ |
| `updateStatus` | ALT-06 | POST | `AlertStatusPayload` | `Alert` | `alert:manage` | Theo `ALERT_FLOW`, mở lại `RESOLVED → IN_PROGRESS` | — (cùng quy tắc; thêm: mở lại bị từ chối nếu trạm đã có cảnh báo mở khác) | READY (BE-08) | R-BIZ, H-BIZ |
| `addNote` | ALT-07 | POST | `{note}` | `Alert` | `alert:manage` | — | — | READY (BE-08) | R-BIZ |
| `addAttachment` | ALT-08 `/alerts/{id}/attachments` | POST | **multipart** `file` (JPEG/PNG) | `Alert` | `alert:manage` | JSON `{name, dataUrl}` | **FRONTEND_ADAPTATION_REQUIRED**: gửi `FormData` thay JSON (FD-22); tối đa 6 → 409 `ATTACHMENT_LIMIT_REACHED`; 413/415/422 | IMPLEMENTED (BE-08) | R-BIZ, H-BIZ |

### 2.9. `journalService` — `mock/journalService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | JRN-01 `/journals` | GET | `JournalFilter` | `FarmJournal[]` | đăng nhập | — | — | READY (BE-08) | R-BIZ |
| `get` | JRN-02 `/journals/{id}` | GET | — | `FarmJournal` | đăng nhập | — | — | READY (BE-08) | R-BIZ, H-BIZ |
| `create` | JRN-03 `/journals` | POST | `JournalInput` với `attachments: []` | 201 `FarmJournal` | `journal:write` | Lưu data URL; `TRAP_REPLACEMENT` đổi phiên | **FRONTEND_ADAPTATION_REQUIRED**: gửi `attachments: []`, sau đó tải từng ảnh bằng JRN-06 (multipart) (FD-22); 422 khi lô/trạm/cảnh báo khác vườn | IMPLEMENTED (BE-08) | R-BIZ, H-BIZ |
| `update` | JRN-04 `/journals/{id}` | PUT | `JournalInput` với `attachments: []` | `FarmJournal` | `journal:write` | Ghi đè danh sách ảnh | **FRONTEND_ADAPTATION_REQUIRED**: form sửa hiện gửi lại `journal.attachments` (`JournalFormDialog.tsx`) → 422; phải gửi `[]` và quản lý ảnh bằng JRN-06/07; nhật ký `TRAP_REPLACEMENT` khóa loại/vườn/trạm/thời điểm (422 `JOURNAL_TYPE_LOCKED`) | IMPLEMENTED (BE-08) | R-BIZ |
| `remove` | JRN-05 `/journals/{id}` | DELETE | — | 204 | `journal:delete` (ADMIN/FARMER) | — | — (409 `TRAP_SESSION_HAS_IMAGES` hiển thị `detail`) | READY (BE-08) | R-BIZ |

Endpoint mới chưa có hàm frontend (thêm ở BE-09): JRN-06 `POST /journals/{id}/attachments`
(multipart, 201 `Attachment`, `journal:write`), JRN-07 `DELETE /journals/{id}/attachments/{attachmentId}`
(204, `journal:write`). Bằng chứng: R-BIZ.

### 2.10. `reportService` — `mock/reportService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | RPT-01 `/reports` | GET | — | `Report[]` (+ `file`) | đăng nhập | — | — | READY (BE-08) | R-BIZ, H-BIZ |
| `generate` | RPT-02 `/reports` | POST | `ReportParams` (`type`, `from`, `to`, `farmId?`, `plotId?`, `stationId?`) | 201 `ReportData` (+ `disclaimer`, `report.file`) | `report:export` | Tính local, lưu metadata | — (tệp CSV được lưu trong MinIO) | READY (BE-08) | R-BIZ, H-BIZ, DOCKER |
| `getData` | RPT-04 `/reports/{id}` | GET | — | `ReportData` (tính lại từ dữ liệu hiện tại) | đăng nhập | — | — | READY (BE-08) | R-BIZ |
| `preview` | RPT-03 `/reports/preview` | POST | `ReportParams` | `ReportData` (`code = XEM-TRUOC`, không lưu) | đăng nhập | — | — | READY (BE-08) | R-BIZ, dev smoke |
| `remove` | RPT-05 `/reports/{id}` | DELETE | — | 204 (xóa cả tệp CSV) | `report:export` | — | — | READY (BE-08) | R-BIZ |

Endpoint mới (tùy chọn, BE-09): RPT-06 `GET /reports/{id}/download` — tải tệp CSV UTF-8 (BOM) đã lưu
lúc tạo, cần `Authorization` (dùng `fetch` + `Blob`, không dùng thẻ `<a href>` trần). Frontend hiện
tự xuất CSV/in phía client — vẫn dùng được. Bằng chứng: R-BIZ, H-BIZ, DOCKER.

### 2.11. `settingsService` — `mock/settingsService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `get` | SET-01 `/settings` | GET | — | `AppSettings` (+ `thresholdsDemoDefault`, `updatedBy`) | đăng nhập | — | — | READY (BE-08) | R-BIZ, H-BIZ, dev smoke |
| `updateThresholds` | SET-02 `/settings/thresholds` | PUT | `{thresholds: AlertThreshold[4]}` | `AppSettings` | `settings:thresholds` (chỉ ADMIN, D02) | Tính lại mức cảnh báo cũ | — (backend **không** viết lại lịch sử cảnh báo; 422 `INVALID_THRESHOLDS`) | READY (BE-08) | R-BIZ, H-BIZ |
| `updateNotifications` | SET-03 `/settings/notifications` | PUT | `NotificationSettings` | `AppSettings` | `settings:thresholds` (chỉ ADMIN, D02 — chứa `minAlertLevel`) | Mọi người dùng | **FRONTEND_ADAPTATION_REQUIRED**: ẩn/khóa form với FARMER/TECHNICIAN (403) | IMPLEMENTED (BE-08) | R-BIZ |
| `updateSchedule` | SET-04 `/settings/schedule` | PUT | `MonitoringScheduleSettings` | `AppSettings` | `settings:schedule` (chỉ ADMIN) | — | — (lịch riêng của trạm qua STA-07) | READY (BE-08) | R-BIZ |
| `getStorageInfo` | SET-05 | GET | — | — | — | Dung lượng LocalStorage | Ẩn thẻ "Lưu trữ" ở chế độ http | DEFERRED (REMOVED_FROM_DEMO) | — |
| `resetDemoData` | — | — | — | — | — | Xóa LocalStorage | Adapter đã trả 501 `NOT_IMPLEMENTED`; ẩn nút | DEFERRED (REMOVED_FROM_DEMO, không ai có `demo:reset`) | — |

### 2.12. `notificationService` — `mock/notificationService.ts`

| Hàm | Endpoint | Method | Request | Response | Quyền | Hành vi mock | Thích ứng frontend | Backend | Bằng chứng |
|---|---|---|---|---|---|---|---|---|---|
| `list` | NTF-01 `/notifications` | GET | — | `Notification[]` (50 mới nhất; `read` theo tài khoản hiện tại) | đăng nhập | `read` toàn cục | — | READY (BE-08) | R-BIZ, H-BIZ |
| `markRead` | NTF-02 `/notifications/{id}/read` | POST | — | 204 (idempotent) | đăng nhập | — | — | READY (BE-08) | R-BIZ |
| `markAllRead` | NTF-03 `/notifications/read-all` | POST | — | 204 (chỉ tài khoản hiện tại) | đăng nhập | — | — | READY (BE-08) | R-BIZ |

Endpoint bổ sung (tùy chọn): NTF-04 `GET /notifications/unread-count` → `{unread}`; frontend hiện tự
đếm từ `list` — không bắt buộc dùng.

## 3. Endpoint backend không có hàm frontend tương ứng

| Endpoint | Mục đích | Hướng dùng ở BE-09 |
|---|---|---|
| TRAP-01 `POST /stations/{id}/trap-sessions` | Thay tấm bẫy (đóng phiên hiện hành, mở phiên mới) | Thêm nút ở chi tiết trạm (FD-34) — hoặc tạo nhật ký `TRAP_REPLACEMENT` (JRN-03) |
| TRAP-02 `POST /trap-sessions/{id}/close` | Kết thúc phiên bẫy | Thêm nút (FD-34) |
| JRN-06, JRN-07 | Ảnh đính kèm nhật ký | Mục 2.9 |
| RPT-06 `GET /reports/{id}/download` | Tải CSV đã lưu | Mục 2.10 |
| NTF-04 `GET /notifications/unread-count` | Đếm chưa đọc | Tùy chọn |
| IMG-01 `GET /images/{token}` | Proxy ảnh ký ngắn hạn | Không gọi trực tiếp: mọi `imageRef`/`url` đã là URL đầy đủ |
| SYS-01..03 | Health/info | Giám sát triển khai |

## 4. Tổng hợp

| Module | Service methods | Backend ready | Adaptation required | Deferred | Blocked |
|---|---:|---:|---:|---:|---:|
| authService | 7 | 2 | 1 | 4 | 0 |
| userService | 7 | 3 | 0 | 4 | 0 |
| farmService | 7 | 6 | 1 | 0 | 0 |
| plotService | 5 | 5 | 0 | 0 | 0 |
| stationService | 13 | 7 | 5 | 1 | 0 |
| detectionService | 6 | 2 | 4 | 0 | 0 |
| monitoringService | 6 | 5 | 1 | 0 | 0 |
| alertService | 8 | 7 | 1 | 0 | 0 |
| journalService | 5 | 3 | 2 | 0 | 0 |
| reportService | 5 | 5 | 0 | 0 | 0 |
| settingsService | 6 | 3 | 1 | 2 | 0 |
| notificationService | 3 | 3 | 0 | 0 | 0 |
| **Tổng** | **78** | **51** | **16** | **11** | **0** |

Mọi phương thức "Adaptation required" đều có endpoint backend đã triển khai và kiểm thử — việc còn
lại nằm ở frontend. 11 phương thức DEFERRED là tính năng PO đã loại khỏi demo (D03) hoặc hoãn
(OD-04 đồng bộ thiết bị).

## 5. Việc frontend phải làm ở BE-09 (theo thứ tự ưu tiên)

1. `VITE_API_MODE=http`, `VITE_API_BASE_URL=https://<host>/api/v1`; CORS backend allowlist origin
   frontend (`CORS_ALLOWED_ORIGINS`).
2. Bỏ mật khẩu hardcode `src/config/demoAccounts.ts` (OD-01); không dùng `refreshToken`.
3. Hỗ trợ `FormData` trong `httpClient.ts` (không đặt `Content-Type` JSON khi body là `FormData`)
   cho DET-02, ALT-08, JRN-06.
4. Nhật ký: gửi `attachments: []` khi tạo/sửa; tải/xóa ảnh qua JRN-06/07.
5. Hiển thị `null` là "—"/"Chưa có dữ liệu" (telemetry, `newCount`, `syncedAt`, `latestRecord`,
   `latestImage`); phân biệt không có dữ liệu với 0 (`hasCurrentData`, `stationsWithData`).
6. Trạm: bỏ `ONLINE` khỏi lựa chọn; ẩn nút "Đồng bộ" (STA-08 DEFERRED); thêm thay bẫy (TRAP-01/02).
7. Nhận diện: `sampleId` thay `sample:<key>`; box thủ công `confidence: null`; xử lý `unchanged`,
   `duplicate`, và `alert` thật trong `SaveDetectionResult`.
8. Quyền: dựa `role.permissions` từ `/auth/me`; SET-03 chỉ ADMIN.
9. Ẩn tính năng REMOVED_FROM_DEMO (quên/đổi mật khẩu, sửa hồ sơ, CRUD user/role, lưu trữ, reset).
10. (Tùy chọn) Nút tải CSV đã lưu (RPT-06), số chưa đọc (NTF-04).

## 6. Kết quả BE-09 (2026-12-19)

Bằng chứng nằm trong `bc15102_fe`:
- `artifacts/be09/integration-matrix.md` / `.json`: ma trận từng phương thức.
- `artifacts/be09/browser-test-report.md`: kịch bản trình duyệt.
- `artifacts/be09/api-contract-smoke.json`: kiểm thử hợp đồng.
- `artifacts/be09/persistence-evidence.txt`: PostgreSQL và MinIO.
- `docs/FRONTEND_INTEGRATION_REPORT.md`.

**Ký hiệu nguồn kiểm chứng:**
- **B:** kiểm thử trình duyệt thật (Chromium, giao diện `VITE_API_MODE=http`).
- **C:** kiểm thử hợp đồng API theo đúng đường dẫn/payload của adapter.

| Module | Phương thức | Trong 78 gốc | Tích hợp & kiểm chứng (B/C) | DEFERRED (ẩn, adapter 501 cục bộ) |
|---|---:|---:|---:|---:|
| authService | 7 | 7 | 3 | 4 |
| userService | 7 | 7 | 3 | 4 |
| farmService | 7 | 7 | 7 | 0 |
| plotService | 5 | 5 | 5 | 0 |
| stationService | 15 | 13 | 14 | 1 |
| detectionService | 6 | 6 | 6 | 0 |
| monitoringService | 6 | 6 | 6 | 0 |
| alertService | 8 | 8 | 8 | 0 |
| journalService | 7 | 5 | 7 | 0 |
| reportService | 6 | 5 | 6 | 0 |
| settingsService | 6 | 6 | 4 | 2 |
| notificationService | 4 | 3 | 4 | 0 |
| **Tổng** | **84** | **78** | **73** | **11** |

**Phương thức mới (BE-09):**
- `stationService.replaceTrap` (TRAP-01), `stationService.closeTrapSession` (TRAP-02)
- `journalService.addAttachment` (JRN-06), `journalService.removeAttachment` (JRN-07)
- `reportService.download` (RPT-06)
- `notificationService.unreadCount` (NTF-04)

Mọi mục "Việc frontend phải làm" ở mục 5 đã hoàn thành. Riêng mục 1 dùng `http://127.0.0.1:8000/api/v1` vì demo chạy cục bộ (D10).

**Lỗi tích hợp phát hiện (đều do frontend, đã sửa):**

| ID | Lỗi | Đã sửa |
|---|---|---|
| BE09-FE-001 | Box model gửi thiếu `source:"MODEL"`, nên số đếm tăng gấp đôi hoặc bị 422 | Gửi `id` + `source:"MODEL"` cho box model |
| BE09-FE-002 | Thời điểm thay bẫy mặc định sớm hơn phiên hiện tại, nên bị 422 | Mặc định dùng giờ máy chủ |
| BE09-FE-003 | Ảnh vườn gửi data URL, nên bị 422 | Chế độ API chỉ gửi `illustration:orchard-N` |

**Thay đổi backend: không có** (không có BE09-BE-xxx).

**Ghi nhận cho PO (đã xử lý ở BE-10A, xem §7):**
- ~~CORS chưa expose `Content-Disposition` cho RPT-06~~ → đã expose (FIX-02).
- ~~`BoundingBoxInput.source` mặc định `MANUAL`~~ → `source` bắt buộc (FIX-01).

## 7. BE-10A — đối soát 78 → 84 và thay đổi hợp đồng (2026-12-19)

- **78** phương thức của BE-08 (§2): 51 READY + 16 FRONTEND_ADAPTATION_REQUIRED + 11 DEFERRED.
- **+6** phương thức frontend viết ở BE-09 cho endpoint đã có, được BE-08 liệt kê ở §3: `stationService.replaceTrap` (TRAP-01), `stationService.closeTrapSession` (TRAP-02), `journalService.addAttachment` (JRN-06), `journalService.removeAttachment` (JRN-07), `reportService.download` (RPT-06), `notificationService.unreadCount` (NTF-04).
- **84** = 78 + 6: 73 INTEGRATED_VERIFIED, 11 DEFERRED_HIDDEN (đúng 11 DEFERRED của BE-08). Bảng từng phương thức (Method / Module / BE-08 status / BE-09 status / Reason / Backend endpoint / Test evidence): `bc15102_fe/artifacts/be10a/method-reconciliation.md`.
- Thay đổi hợp đồng BE-10A: DET-03 `boxes[].source` bắt buộc (`MODEL` | `MANUAL`); RPT-06 header `Content-Disposition` đọc được qua CORS. Không endpoint mới, không migration.

