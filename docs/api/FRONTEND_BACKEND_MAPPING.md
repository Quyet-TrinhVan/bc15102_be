# Frontend ↔ Backend Mapping

> BE-05 — kết quả audit frontend `bc15102_fe` (chỉ đọc, không sửa); cập nhật BE-06 (quyết định PO
> OD-01..OD-15 áp dụng, mục 4; ADAPT mới FD-31..FD-38); cập nhật BE-07 (D01–D10; ADAPT mới
> FD-39..FD-46; DET/MON/IMG đã IMPLEMENTED); cập nhật BE-08 (D01–D09; ADAPT mới FD-47..FD-53;
ALT/JRN/RPT/SET/NTF/STA-11..13 đã IMPLEMENTED — tích hợp frontend **chưa** làm, BE-09; danh sách
từng phương thức: [FRONTEND_INTEGRATION_CHECKLIST.md](FRONTEND_INTEGRATION_CHECKLIST.md)). Endpoint ID tham chiếu
> [API_SPECIFICATION.md](API_SPECIFICATION.md); bảng/cột tham chiếu
> [DATA_DICTIONARY.md](../architecture/DATA_DICTIONARY.md).

## 1. Hiện trạng frontend (evidence)

| Hạng mục | Hiện trạng | Nguồn |
|---|---|---|
| Chế độ service | `VITE_API_MODE=mock` (mặc định) hoặc `http`; facade `src/services/index.ts` chọn implementation | `src/services/index.ts`, `src/config/env.ts` |
| HTTP adapter | Đã định nghĩa path/method REST cho mọi service; base URL `VITE_API_BASE_URL` | `src/services/api/index.ts`, `src/services/api/httpClient.ts` |
| Dữ liệu mock | Seed + LocalStorage; logic nghiệp vụ (đếm, cảnh báo, báo cáo) chạy trong trình duyệt | `src/services/mock/*.ts`, `src/mocks/seed/*` |
| Kiểu dữ liệu | `ID = string`; enum UPPER_CASE; thời gian ISO string | `src/types/entities.ts`, `api.ts`, `views.ts` |
| Lỗi | Đọc `detail` (string) và `errors` (map field → message); map status 400/422 → `VALIDATION`, 401, 403, 404, 409, 501 | `src/services/api/httpClient.ts` |
| Auth | `Authorization: Bearer`; `AuthSession` có `refreshToken`; 3 demo account trong `src/config/demoAccounts.ts` (mật khẩu hardcode — không sao chép) | `src/services/api/httpClient.ts`, `src/stores/authStore.ts` |
| Ảnh | Ảnh nén phía client thành data URL base64 (≤ 10 MB, JPEG/PNG/WEBP) và gửi trong JSON | `src/utils/file.ts`, `DetectionPage.tsx` |
| Phân trang | Không có server-side pagination; lọc/sort phía client; `limit` cho detections và activities | `src/services/api/index.ts` |
| Quyền | Component `Can` + `DEFAULT_ROLES` (permission matrix) | `src/mocks/seed/constants.ts`, `src/components/common/Can.tsx` |

## 2. Page → service → endpoint → schema → entities

| Page (route) | Service call (frontend) | Endpoint | Request / Response schema | Entities |
|---|---|---|---|---|
| Login (`/login`) | `authService.login` | AUTH-01 | `LoginRequest` / `AuthSessionResponse` | (cấu hình demo, không bảng) |
| Forgot password (`/forgot-password`) | `forgotPassword`, `resetPassword` | — | — | REMOVED_FROM_DEMO |
| Mọi trang (guard, header) | `authService.me`, `logout`; `notificationService.list/markRead/markAllRead` | AUTH-02/03, NTF-01..03 | `AuthSessionResponse`; `Notification[]` | notifications |
| Profile (`/profile`) | `authService.updateProfile`, `changePassword` | — | — | REMOVED_FROM_DEMO (trang chỉ đọc) |
| Dashboard (`/dashboard`) | `monitoringService.getDashboardMetrics`, `getTrend`, `listActivities`; `detectionService.list`; `alertService.list`; `stationService.list` | MON-01, MON-02, MON-06, DET-05, ALT-01, STA-01 | `DashboardMetrics`, `TrendData`, `Activity[]`, `LatestDetectionItem[]`, `AlertRow[]`, `StationSnapshot[]` | farms, stations, trap_sessions, trap_images, detections, alerts, activities, alert_thresholds |
| Farms (`/farms`) | `farmService.list/create/update/remove/listRegions` | FARM-01/03/04/06, REG-01 | `FarmInput` / `FarmSummary[]`, `Farm` | regions, farms, plots, stations |
| Farm detail (`/farms/:id`) | `farmService.get/updateImage`; `plotService.list/create/update/remove`; `stationService.list`; `monitoringService.comparePlots` | FARM-02/05, PLOT-01..05, STA-01, MON-05 | `PlotInput` / `Plot` | farms, plots, stations, detections |
| Stations (`/stations`) | `stationService.list/create/update/remove/sync` | STA-01/03/04/05/08 | `StationInput` / `StationSnapshot`, `Station` | stations, station_configs, trap_sessions, activities |
| Station detail (`/stations/:id`) | `stationService.get/getConfiguration/updateConfiguration/listImages/listTrapSessions/listMaintenance/addMaintenance/removeMaintenance`; `monitoringService.getTrend/listRecords`; (mới, BE-09) thay tấm bẫy / đóng phiên | STA-02, STA-06/07, STA-09..13, TRAP-01/02, MON-02/03 | `StationConfiguration`, `CaptureImage[]`, `TrapSessionSummary[]`, `MaintenanceRecord` | stations, station_configs, trap_sessions, trap_images, detections, maintenance_records, journals |
| AI detection (`/ai-detection`) | `detectionService.listSamples/analyze/save/discard/list` | DET-01..05 | multipart / `AnalyzeImageResult`; `SaveDetectionPayload` / `SaveDetectionResult` | trap_images, detections, detection_boxes, alerts, alert_events, notifications, activities; MinIO |
| Monitoring (`/monitoring`) | `monitoringService.listRecords/getStats/getTrend/comparePlots`; `detectionService.get` | MON-02..05, DET-06 | `MonitoringFilter` / `MonitoringRow[]`, `MonitoringStats`, `PlotComparisonItem[]`, `DetectionWithContext` | detections, trap_images, stations, plots, trap_sessions, alert_thresholds |
| Alerts (`/alerts`) | `alertService.list/counts` | ALT-01/02 | `AlertRow[]`, `AlertCounts` | alerts, stations, plots, farms |
| Alert detail (`/alerts/:id`) | `alertService.get/acknowledge/assign/updateStatus/addNote/addAttachment`; `userService.list`; `journalService.create` | ALT-03..08, USR-01, JRN-03 | `AlertDetailBundle`, `Alert` | alerts, alert_events, attachments, journals, detections, trap_images |
| Journals (`/journals`) | `journalService.list/get/create/update/remove` | JRN-01..07 | `JournalInput` / `FarmJournal` | journals, attachments, trap_sessions |
| Reports (`/reports`) | `reportService.list/generate/getData/preview/remove` | RPT-01..05 | `ReportParams` / `Report`, `ReportData` | reports (+ đọc mọi bảng nghiệp vụ) |
| Settings (`/settings`) | `settingsService.get/updateThresholds/updateNotifications/updateSchedule/getStorageInfo/resetDemoData`; `userService.list/listRoles/create/update/remove/updateRolePermissions` | SET-01..04, USR-01, ROLE-01 | `AppSettings` | alert_thresholds, app_settings |
| Support (`/support`) | — (nội dung tĩnh) | — | — | — |

## 3. Discrepancies và phân loại

Phân loại: **KEEP** (backend làm theo frontend), **ADAPT** (backend đổi contract; frontend phải sửa ở
BE-09), **REMOVE_FROM_DEMO** (không hỗ trợ), **DEFER** (hoãn), **OWNER_DECISION_REQUIRED** (OD-xx,
mục 4).

| # | Hạng mục | Frontend hiện tại | Backend đề xuất | Phân loại | Lý do |
|---|---|---|---|---|---|
| FD-01 | Path, method, query REST | `services/api/index.ts` | Giữ nguyên | KEEP | Adapter đã có; giảm thay đổi frontend |
| FD-02 | Raw body, array, camelCase, UPPER_CASE, 204 | Như ADR-030 | Giữ nguyên | KEEP | ADR-030 ACCEPTED |
| FD-03 | `ID = string` | string | BIGINT trong DB, xuất chuỗi số | KEEP | Không đổi kiểu frontend |
| FD-04 | Error body | `detail`, `errors` | Đã có trong `configs/responses.py` | KEEP | BE-03 |
| FD-05 | Upload ảnh nhận diện | JSON `AnalyzeImagePayload` có `imageRef` data URL đã nén | `multipart/form-data` (`file`, `stationId`, `capturedAt?`), ảnh gốc | ADAPT | D03 (multipart); base64 tăng 33% kích thước; nén lại làm giảm chất lượng đầu vào model |
| FD-06 | `DetectionMode` | `DEMO_SEED`, `SIMULATED` | Thêm `MODEL`; backend chỉ trả `MODEL` | ADAPT + REMOVE_FROM_DEMO (2 mode cũ) | D03: detection mode mới cho inference thật; không tạo fake detection |
| FD-07 | `imageRef` | data URL / `sample:` / SVG, lưu vĩnh viễn | URL tuyệt đối ngắn hạn qua proxy backend có token ký (OD-10), sinh mỗi response; thêm `annotatedImageRef` | ADAPT | DB không lưu binary/URL |
| FD-08 | WEBP | Frontend chấp nhận | Backend chỉ JPEG/PNG (`ALLOWED_IMAGE_TYPES`) | ADAPT | Cấu hình BE-03; frontend bỏ WEBP khỏi `accept` |
| FD-09 | Box `confidence` | `number` | `number \| null` (box `MANUAL` = null) | ADAPT | Không bịa confidence cho box người dùng vẽ |
| FD-10 | `SaveDetectionResult.record` khi REJECTED | Placeholder rỗng | `null` | ADAPT | Không có bản ghi giám sát cho kết quả bị loại |
| FD-11 | `capturedAt` | Thời điểm upload | Field tùy chọn; thiếu → giờ nhận + `capturedAtSource=UPLOAD_TIME` | ADAPT | Ảnh tải lên có thể chụp trước đó; đếm theo thời điểm chụp |
| FD-12 | Ảnh trùng | Không kiểm tra | `UNIQUE(trap_session_id, sha256)` (migration `7c3e91d2a4b6`); nháp → trả lại kết quả; đã xác minh → 409 | ADAPT (OD-12 đã quyết định) | Tránh đếm trùng trong một phiên bẫy |
| FD-13 | `listSamples` | Ảnh mẫu SVG | 10 ảnh thật cục bộ làm mẫu (BE-07) | ADAPT (OD-03 đã quyết định) | SVG không phải ảnh bẫy; không dùng làm đầu vào model |
| FD-14 | Station sync | Giả lập telemetry (pin, tín hiệu, ảnh mới) | STA-08 DEFERRED (route không đăng ký); telemetry `null` | DEFER (OD-04 đã quyết định) | Không có thiết bị/gateway; không tạo dữ liệu giả |
| FD-15 | `refreshToken` | Trong `AuthSession` | Không trả | ADAPT / REMOVE_FROM_DEMO | ADR-012: không refresh token |
| FD-16 | Quên/đặt lại/đổi mật khẩu, sửa hồ sơ | Có trang/form | Không đăng ký route | REMOVE_FROM_DEMO | D03 |
| FD-17 | CRUD user, sửa permission role | Settings → Người dùng/Vai trò | Chỉ `GET /users`, `GET /roles` | REMOVE_FROM_DEMO | D03: chưa có CRUD user; ma trận quyền tĩnh |
| FD-18 | Mật khẩu demo hardcode | `src/config/demoAccounts.ts` | Credentials chỉ trong `.env` backend (BE-06, mật khẩu khác frontend) | ADAPT (OD-01: frontend bỏ ở BE-09) | AGENTS §13 |
| FD-19 | `resetDemoData`, `getStorageInfo` | Mock; HTTP adapter trả 501 | Không triển khai | REMOVE_FROM_DEMO | Chỉ có ý nghĩa với LocalStorage |
| FD-20 | Dữ liệu nghiệp vụ trong LocalStorage | Mock store | PostgreSQL + MinIO | REMOVE (khi `VITE_API_MODE=http`) | Mục tiêu demo thực tế |
| FD-21 | Ảnh vườn tải lên | `illustration:<variant>` hoặc data URL | Chỉ `illustration:<variant>` (CHECK); upload DEFER | DEFER (OD-07) | Không lưu base64 trong DB |
| FD-22 | Đính kèm cảnh báo/nhật ký | data URL trong JSON (tối đa 6) | Multipart riêng (ALT-08, JRN-06; xóa JRN-07), lưu MinIO private `attachments/…`, `url` = `dataUrl` = URL ký ngắn hạn; `JournalInput.attachments` phải rỗng | ADAPT (OD-06/D06, IMPLEMENTED BE-08) | Không lưu binary trong DB |
| FD-23 | `regionId` khi tạo vườn | Không có trong `FarmInput` | `regionId` tùy chọn; thiếu → gán vùng duy nhất trong PostgreSQL; 0 hoặc ≥ 2 vùng → `422 REGION_REQUIRED` | KEEP (OD-08, IMPLEMENTED BE-06) | `farms.region_id` NOT NULL |
| FD-24 | Trạng thái đã đọc thông báo | Toàn cục | Theo tài khoản demo: bảng `notification_reads` (migration `7c3e91d2a4b6`); NTF-01..04 IMPLEMENTED BE-08 (D05) | KEEP (API không đổi; ngữ nghĩa theo tài khoản) | Mỗi người đọc thông báo của mình |
| FD-25 | Bộ lọc ngày `from`/`to` | `YYYY-MM-DD` local | Biên ngày Asia/Ho_Chi_Minh → UTC | ADAPT (ngữ nghĩa, không đổi tham số) | Lưu UTC, hiển thị giờ VN |
| FD-26 | Ngưỡng cảnh báo | Seed 0/3/5/7 | Bảng `alert_thresholds`, seed DEMO_DEFAULT bằng `scripts.seed_demo` (BE-06) | KEEP (OD-05 đã quyết định) | Không hardcode ngưỡng trong code/migration |
| FD-27 | `newCount` giảm (bẫy bị làm sạch không ghi nhật ký) | Có thể âm/0 | `null` (không xác định) | ADAPT | Không bịa số rầy mới |
| FD-28 | Phân quyền theo vườn (`farmIds`) | Có field, mock không lọc | Không lọc trong demo | KEEP (OD-02) | Không có user management |
| FD-29 | Email/SMS thông báo | Cờ `emailSimulated`/`smsSimulated` | Chỉ lưu cờ, không gửi | KEEP | Demo |
| FD-30 | Báo cáo PDF/CSV | Tạo ở frontend | `ReportData` như cũ; **thêm** tệp CSV UTF-8 lưu trong MinIO khi tạo (RPT-02) và tải bằng RPT-06 (D07) — frontend vẫn có thể tự xuất CSV/in | KEEP + tùy chọn ADAPT (nút tải tệp đã lưu) | Báo cáo đã lưu có tệp thật, không URL giả |
| FD-31 | Telemetry trạm (`batteryPercent`, `signalLabel`, `lastSyncAt`, `lastCaptureAt`), `firmwareVersion`, `poleHeightM` | Luôn có giá trị (mock) | `null` khi chưa biết; trạm mới `syncStatus = NEVER` | ADAPT (BE-09: hiển thị "—"/"Chưa đồng bộ") | Không tạo pin/tín hiệu/thời điểm đồng bộ giả |
| FD-32 | `deviceStatus` khi tạo/sửa trạm | Form mặc định `ONLINE` | Người dùng chỉ đặt `OFFLINE`/`MAINTENANCE`/`ERROR`; `ONLINE` → `422 DEVICE_STATUS_NOT_MANUAL` | ADAPT (BE-09: mặc định `OFFLINE`, bỏ `ONLINE` khỏi lựa chọn) | Không tạo trạng thái online giả (OD-04) |
| FD-33 | `TrapSession.imageSeed` | Có (vẽ ảnh mock) | Không trả | ADAPT | Chỉ phục vụ ảnh SVG mock |
| FD-34 | Thay tấm bẫy / đóng phiên bẫy | Không có thao tác (mock tự đổi phiên) | TRAP-01 `POST /stations/{id}/trap-sessions`, TRAP-02 `POST /trap-sessions/{id}/close` | ADAPT (thêm nút ở BE-09) | Phiên bẫy là nền tảng đếm (DETECTION_WORKFLOW §8) |
| FD-35 | `StationSnapshot.latestRecord`, `latestImage` | Từ dữ liệu mock | IMPLEMENTED BE-08: quan sát `VERIFIED`/`ADJUSTED` mới nhất của trạm và ảnh của nó (URL ký ngắn hạn), `null` khi chưa có; thêm `hasCurrentData`; `latestCount` = quan sát mới nhất trong phiên ACTIVE | ADAPT (hiển thị `null`) | Không bịa số đếm |
| FD-36 | Tạo trạm tạo bảo trì "Lắp đặt" | Mock tạo | Không tạo | ADAPT | Không khẳng định lắp đặt vật lý; không chặn xóa trạm vừa tạo |
| FD-37 | Ma trận quyền | `DEFAULT_ROLES` | Thu hẹp: FARMER không `farm:write`/`station:sync`; TECHNICIAN không `settings:*` (OD-16 → D01 BE-07, D02 BE-08: chỉ ADMIN đổi ngưỡng/cài đặt chung/lịch chung; TECHNICIAN đổi cấu hình/lịch chụp trạm và bảo trì); không ai có `users:manage`/`demo:reset` | ADAPT (frontend dùng `role.permissions` từ `/auth/me`) | API_SPECIFICATION §3 |
| FD-39 | `SampleImage` | `sampleKey`, `stationId`, `expectedCount` có giá trị | `key` = `sampleId` gửi trong DET-02; `stationId` = `null`, `expectedCount` = `null`; `imageRef` ký ngắn hạn | ADAPT (BE-09) | Ảnh mẫu thật không thuộc trạm/thời điểm nào; không có "đáp án" để so model (D04) |
| FD-40 | Chọn ảnh mẫu khi analyze | Mock đọc `sample:<key>` | Gửi `sampleId` (+ `stationId`, `capturedAt?`) bằng multipart/form-urlencoded, không gửi file | ADAPT (BE-09) | Backend sao chép ảnh mẫu thành ảnh bẫy mới |
| FD-41 | `LatestDetectionItem[]` (DET-05) | Gồm cả nháp | Mặc định **không** gồm `PENDING`; `verification=PENDING`/`ALL` để xem | ADAPT (BE-09) | Bản nháp không phải quan sát (D07) |
| FD-42 | `syncedAt` của ảnh/bản ghi | Có giá trị | `null` (upload thủ công không phải đồng bộ thiết bị) | ADAPT (BE-09: hiển thị "—") | D02 |
| FD-43 | `SaveDetectionResult` | `{record, detection, alert?}` | Thêm `unchanged` (gửi lại y hệt → `true`); `alert` = cảnh báo thật từ alert engine BE-08 hoặc `null`; backend suy ra `VERIFIED`/`ADJUSTED` từ thay đổi box — gửi sai → 422 `VERIFICATION_MISMATCH`; ngưỡng thiếu → 503 | ADAPT (BE-09) | D04 BE-08; tránh trạng thái không khớp dữ liệu |
| FD-44 | Box thủ công gửi lên | `confidence: 1` | `confidence: null`; không gửi `id` cho box mới; box `MODEL` chỉ đổi `rejected` | ADAPT (BE-09) | Không bịa confidence (FD-09) |
| FD-45 | Trường mới trong response monitoring | — | `TrendData.thresholdsDemoDefault`; `PlotComparisonItem.observationCount`, `hasCurrentData`; `DashboardMetrics.stationsWithData`; `AnalyzeImageResult.duplicate` | ADAPT (BE-09: phân biệt "không có dữ liệu" với 0) | Zero ≠ missing |
| FD-46 | Lỗi analyze mới | — | 411 `UPLOAD_SIZE_REQUIRED`, 503 `AI_DISABLED`, 409 `IMAGE_ALREADY_PROCESSED`/`TRAP_SESSION_CONFLICT`, 422 `INVALID_CAPTURE_TIME`/`TRAP_SESSION_NOT_FOUND` | ADAPT (BE-09: hiển thị `detail`) | API_SPECIFICATION DET-02 |
| FD-47 | Alert engine | Mock tạo cảnh báo mới mỗi lần mức tăng trong phiên (`evaluateAlertRule`) | Một cảnh báo mở mỗi trạm (episode); mức tăng cập nhật tại chỗ (sự kiện `UPDATED`); ảnh đến muộn không tạo cảnh báo; không tự đóng | ADAPT (hành vi; API không đổi) | D04; DETECTION_WORKFLOW §9.2 |
| FD-48 | Đổi ngưỡng | Mock tính lại mức của bản ghi/cảnh báo cũ (`recomputeRecordLevels`) | Cảnh báo giữ snapshot; chỉ mức rủi ro của quan sát (tính khi đọc) theo ngưỡng mới | ADAPT (hành vi) | Không viết lại lịch sử (H) |
| FD-49 | SET-03 tùy chọn thông báo | Mọi người dùng sửa | Chỉ ADMIN (`settings:thresholds`, chứa `minAlertLevel`) | ADAPT (ẩn/khóa form) | D02 |
| FD-50 | Sửa nhật ký có ảnh | Form gửi lại `attachments` (`JournalFormDialog.tsx`) | `attachments` phải `[]` (422 nếu có); nhật ký `TRAP_REPLACEMENT` khóa loại/vườn/trạm/thời điểm (`JOURNAL_TYPE_LOCKED`) | ADAPT | Ảnh quản lý qua JRN-06/07 |
| FD-51 | Mở lại cảnh báo | Luôn cho `RESOLVED → IN_PROGRESS` | Từ chối (422) khi trạm đã có cảnh báo mở khác | ADAPT (hiển thị `detail`) | Một cảnh báo mở mỗi trạm |
| FD-52 | Bảo trì | Mock đổi trạng thái/pin trạm | Không đổi `deviceStatus`/pin/`lastSyncAt` (D02) | ADAPT (hành vi) | Không giả lập thiết bị |
| FD-53 | Endpoint mới tùy chọn | — | RPT-06 tải CSV, NTF-04 đếm chưa đọc; field mới `disclaimer`, `report.file`, `thresholdsDemoDefault`, `updatedBy`, `hasCurrentData` | ADAPT tùy chọn | Mở rộng không phá vỡ |
| FD-38 | Validation vườn/lô | Zod: diện tích > 0, năm trồng ≤ năm hiện tại | Cùng quy tắc ở backend (`0 < areaHa`, vườn ≤ 10000, lô ≤ 1000, `1980 ≤ plantingYear ≤ năm hiện tại`) | KEEP | Không tin validation phía client |

## 4. Owner decisions (OD)

Quyết định PO được ban hành cùng prompt BE-06 (OD-01..OD-15). Cột "Áp dụng" ghi nơi đã/ sẽ thực hiện.

| ID | Câu hỏi | Quyết định PO | Áp dụng |
|---|---|---|---|
| OD-01 | Bỏ mật khẩu demo hardcode khỏi frontend (`demoAccounts.ts`)? | Bỏ ở BE-09 | BE-06: backend dùng mật khẩu riêng trong `.env`; frontend BE-09 |
| OD-02 | Hồ sơ demo account, phân quyền theo vườn? | 3 tài khoản ADMIN/FARMER/TECHNICIAN; không phân quyền theo vườn | IMPLEMENTED BE-06 (`farmIds = []`) |
| OD-03 | Ảnh mẫu cho DET-01? | 10 ảnh thật cục bộ làm mẫu | IMPLEMENTED BE-07 (D04, `scripts.import_sample_images`) |
| OD-04 | Station sync khi không có thiết bị thật? | Hoãn đồng bộ thiết bị vật lý | BE-06: STA-08 không đăng ký, không telemetry/`ONLINE` giả |
| OD-05 | Ngưỡng DEMO_DEFAULT `0/3/5/7`? | Duyệt, cấu hình được | IMPLEMENTED BE-06 (seed tường minh, đánh dấu DEMO_DEFAULT) |
| OD-06 | Giữ đính kèm ảnh cảnh báo/nhật ký? | Giữ | IMPLEMENTED BE-08 (D06: MinIO private, DB chỉ metadata) |
| OD-07 | Upload ảnh vườn? | Hoãn; giữ illustration | IMPLEMENTED BE-06 (FARM-05 chỉ `illustration:<variant>`) |
| OD-08 | Gán vùng khi tạo vườn? | Vùng lấy từ PostgreSQL | IMPLEMENTED BE-06 (REG-01, `REGION_REQUIRED`) |
| OD-09 | Trạng thái đọc thông báo? | Theo tài khoản demo | Schema BE-06 (`notification_reads`); API IMPLEMENTED BE-08 (D05) |
| OD-10 | Truy cập ảnh? | Proxy backend, token ký ngắn hạn | IMPLEMENTED BE-07 (D03, IMG-01) |
| OD-11 | Dọn kết quả nháp bị bỏ dở? | Bỏ thủ công; không có lịch dọn tự động | IMPLEMENTED BE-07 (D08, DET-04) |
| OD-12 | Quy tắc ảnh trùng? | Theo phiên bẫy; migration sửa được phép, không sửa `409f024fc5ef` | Schema BE-06 (`uq_trap_images_trap_session_id_sha256`) |
| OD-13 | `python-multipart`? | Chấp thuận tại BE-07 | IMPLEMENTED BE-07 (D06, 0.0.37) |
| OD-14 | Migration development database? | Cho phép sau kiểm tra an toàn | BE-06: dev DB → `7c3e91d2a4b6` (đã backup trước) |
| OD-15 | Thay đổi frontend (ADAPT)? | Chấp thuận nguyên tắc; làm ở BE-09 | BE-09 (FD-05..FD-46) |
| OD-16 | TECHNICIAN có được sửa ngưỡng cảnh báo và lịch chụp (`settings:thresholds`, `settings:schedule`) như frontend? | **Quyết định PO tại BE-07 (D01):** chỉ ADMIN đổi ngưỡng; TECHNICIAN đổi cấu hình và lịch chụp trạm của mình; cài đặt chung chỉ ADMIN | IMPLEMENTED BE-08 (SET-02/03/04 chỉ ADMIN — D02) |

## 5. Kết quả BE-09 — trạng thái các mục ADAPT/DEFER (2026-12-19)

Mọi mục ADAPT đã được thực hiện ở frontend `bc15102_fe`, không đổi contract backend.
- Chi tiết: `bc15102_fe/docs/FRONTEND_INTEGRATION_REPORT.md`.
- Bằng chứng: `bc15102_fe/artifacts/be09/`.

| Mục | Trạng thái BE-09 | Cách thực hiện / bằng chứng |
|---|---|---|
| FD-05, FD-08, FD-11 | RESOLVED | DET-02 multipart với ảnh gốc (không nén; byte trên MinIO bằng tệp nguồn), chỉ JPEG/PNG ≤ 10 MB, `capturedAt` tùy chọn (E2E-06) |
| FD-06, FD-13, FD-39, FD-40 | RESOLVED | Chỉ dùng kết quả model thật; ảnh mẫu thật gửi `sampleId` = `key` (E2E-05) |
| FD-07 | RESOLVED | `SignedImage` dùng URL ký ngắn hạn, tự tải lại khi hết hạn; xem `annotatedImageRef` |
| FD-09, FD-44 | RESOLVED | Box thủ công `confidence:null`, không gửi `id`. Box model gửi `id` + `source:"MODEL"` (lỗi BE09-FE-001 đã sửa) |
| FD-10, FD-43 | RESOLVED | Xử lý `record:null`, `unchanged`, `alert` thật, 422 `VERIFICATION_MISMATCH` |
| FD-12, FD-46 | RESOLVED | Banner duplicate; lỗi hiển thị `detail` + `requestId`; nút hủy chờ (AbortController) |
| FD-14 | DEFERRED (ẩn) | Nút "Đồng bộ" chỉ có ở chế độ mock |
| FD-15, FD-18 | RESOLVED | Không dùng `refreshToken`; bỏ mật khẩu hardcode (`demoAccounts.ts` chỉ còn email) |
| FD-16, FD-17, FD-19 | REMOVED_FROM_DEMO (ẩn) | Adapter trả 501 cục bộ; UI ẩn hoặc chỉ cho xem |
| FD-20 | RESOLVED | Chế độ http không dùng LocalStorage cho dữ liệu nghiệp vụ; mock bị tree-shake khỏi bundle |
| FD-21 | RESOLVED | Chế độ API: "Đổi hình minh họa" chỉ gửi `illustration:orchard-N` (lỗi BE09-FE-003 đã sửa) |
| FD-22, FD-50 | RESOLVED | ALT-08, JRN-06/07 dùng multipart; `attachments: []`; khóa nhật ký `TRAP_REPLACEMENT` (E2E-07/08, C) |
| FD-25 | RESOLVED | Ngày theo Asia/Ho_Chi_Minh (`todayVN`), giá trị chỉ có ngày không lệch |
| FD-27, FD-31, FD-35, FD-42, FD-45 | RESOLVED | `null` hiển thị "—" hoặc "Chưa có dữ liệu"; `hasCurrentData`/`stationsWithData` tách biệt với 0 (E2E-02/03) |
| FD-32 | RESOLVED | Mặc định OFFLINE; ONLINE bị khóa (C: ONLINE → 422) |
| FD-33, FD-36 | RESOLVED | Không phụ thuộc `imageSeed`; không tạo bảo trì "Lắp đặt" |
| FD-34 | RESOLVED | Nút "Thay tấm bẫy" / "Kết thúc phiên" (E2E-04; C: TRAP-01/02; lỗi BE09-FE-002 đã sửa) |
| FD-37, FD-49 | RESOLVED | Quyền lấy từ `role.permissions`; SET-03 chỉ ADMIN (E2E-11; C: farmer 403) |
| FD-41 | RESOLVED | Danh sách mặc định không có `PENDING`; tab trạm lọc theo trạng thái xác minh |
| FD-47, FD-48, FD-51, FD-52 | RESOLVED | Không tự suy luận vòng đời ở client; 409/422 thì tải lại và hiển thị `detail`. Văn bản ghi rõ đổi ngưỡng không viết lại cảnh báo cũ và bảo trì không đổi trạng thái thiết bị |
| FD-53, FD-30 | RESOLVED | RPT-06 tải CSV qua `fetch` + Blob (E2E-10, UTF-8 BOM), NTF-04 cho chuông thông báo, hiển thị `disclaimer`/`thresholdsDemoDefault` |

## 6. BE-10A — đóng tích hợp (2026-12-19)

| Mục | Thay đổi | Bằng chứng |
|---|---|---|
| FD-44 / DET-03 | `boxes[].source` **bắt buộc**; box `MODEL` bất biến trừ `rejected`, thuộc đúng detection, không trùng; box `MANUAL` không mang `id` box model → 422 (`VALIDATION_ERROR` / `INVALID_BOUNDING_BOX`) | `tests/integration/test_detection_api_real.py::test_box_source_contract_on_real_inference`; trình duyệt F01 (body gửi 13 `MODEL` + 1 `MANUAL`) |
| FD-53 / RPT-06 | CORS expose `Content-Disposition`; frontend đọc `filename*` rồi mới dự phòng `report.file.fileName` | `test_app_mocked` (CORS), `test_business_api_real` (download cross-origin, ẩn danh 401); trình duyệt F02 |
| FD-34 / JRN-03 `TRAP_REPLACEMENT` | Không đổi hợp đồng. Frontend gửi thời điểm bấm Lưu (đồng hồ trình duyệt) và chặn trước thời điểm không hợp lệ | `test_trap_replacement_journal_after_a_fresh_photo`; trình duyệt F03a/F03b; `artifacts/be10a/database-evidence/` |
| NTF-01..04 | Không đổi. Trạng thái đọc theo từng tài khoản (`notification_reads`) đã kiểm chứng bằng 2 context trình duyệt | Trình duyệt F04a/F04b |

Đối soát 78 → 84 phương thức: `bc15102_fe/artifacts/be10a/method-reconciliation.md`.


## 7. BE-10A.1 — quan sát lịch sử DEMO (2026-12-19)

| Mục | Backend | Frontend | Bằng chứng |
|---|---|---|---|
| FD-11 / DET-02 `capturedAt` | Cờ `DEMO_HISTORICAL_OBSERVATIONS_ENABLED`: `capturedAt` = thời điểm quan sát do người dùng chọn (`DEMO_OBSERVATION`), cho phép quá khứ, tự tạo phiên `DEMO_HISTORICAL` đã đóng; cờ tắt → quy tắc cũ | Nhãn "Thời điểm quan sát" + thẻ "Chế độ DEMO" khi `settings.demoHistoricalObservations = true`; ô nhập hiểu là giờ Việt Nam (+07:00) bất kể múi giờ trình duyệt (`fromVNInputValue`); chặn thời điểm tương lai trước khi gửi; xóa thời điểm khi đặt lại form | `test_historical_demo_real.py`, trình duyệt H01–H05 |
| DET-02 response | `trapSession` (phiên được gắn, gồm `origin`) | Dòng "Phiên bẫy" và ghi chú "phiên lịch sử DEMO, tự tạo" | H02–H04 |
| Trùng ảnh | `(stationId, capturedAt, sha256)` cho DEMO; `(trapSessionId, sha256)` khi để trống thời điểm | Thông báo trùng theo chế độ | T08–T13 |
| `TrapSession.origin` | `FIELD` / `DEMO_HISTORICAL` | Thẻ "Phiên lịch sử DEMO" trong giám sát | H06 |
| `MonitoringRecord.capturedAtSource` | Trường mới | Thẻ DEMO ở cột thời điểm; CSV xuất thêm cột "Nguồn thời điểm"; cột "Cuối phiên" đổi tên "Cao nhất trong phiên" | H06 |
| SET-01 `demoHistoricalObservations` | Chỉ đọc, phản ánh cờ máy chủ | Quyết định hiển thị; backend vẫn kiểm tra | T14 |
| Báo cáo | Ghi chú "Kỳ báo cáo có N quan sát lịch sử DEMO" | Hiển thị trong `disclaimer` | H07 |

Mock mode không đổi hành vi (không có cờ → giao diện chế độ thường).

## 8. Cảnh báo 3 mức (2026-12-27, quyết định PO)

| Mục | Backend | Frontend |
|---|---|---|
| Mức cảnh báo | Chỉ cấu hình/phát sinh `NORMAL`, `WATCH`, `CRITICAL`; `WARNING` giữ cho dữ liệu cũ (không migration). SET-02 nhận đúng 3 mức và xóa dòng `WARNING` cũ; SET-03 `minAlertLevel` ∈ `WATCH`/`CRITICAL`. Seed DEMO_DEFAULT `0/5/7` | Patch PO "Sửa web 3 mức": `RISK_LEVELS` 3 mức, chọn mức tối thiểu `WATCH`/`CRITICAL`, trang đăng nhập "3 cấp độ", mock seed `0/5/7`, `DB_VERSION = 4`. `RISK_META.WARNING` giữ để hiển thị dữ liệu cũ |

