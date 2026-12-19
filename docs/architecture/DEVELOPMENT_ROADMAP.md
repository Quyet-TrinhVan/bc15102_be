# Development Roadmap — AgriGuard AI Backend

Lộ trình phát triển backend cho bản demo. Không gán effort hoặc deadline.

Liên quan: [ARCHITECTURE.md](ARCHITECTURE.md), [ADR.md](ADR.md), [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md), [AGENTS.md](../../AGENTS.md).

> **Roadmap mới (từ BE-03):** PO gộp các task foundation cũ (BE-03 → BE-11, BE-13 và một phần BE-14) thành **BE-03 Backend Core Foundation & Real Infrastructure** và đánh số lại thành BE-00 → BE-10. Bảng ánh xạ ở cuối tài liệu.

## Quy ước trạng thái

| Status | Ý nghĩa |
|---|---|
| COMPLETED | Đã thực hiện, Execution Gate PASS và được PO xác nhận |
| IN_REVIEW | Đã thực hiện, chờ PO review |
| NOT_STARTED | Chưa thực hiện |
| BLOCKED | Không thể bắt đầu vì thiếu điều kiện tiên quyết |

Mỗi task có hai loại gate riêng: **Execution Gate** (task làm đúng phạm vi và tiêu chí) và **Readiness Gate(s)** (backend/hạ tầng có hoạt động thực tế hay không).

## Tổng quan

| Task | Description | Current status |
|---|---|---|
| BE-00 | Existing Codebase Audit | COMPLETED |
| BE-01 | Repository Hygiene & Dependencies | COMPLETED |
| BE-02 | Architecture & Coding Rules | COMPLETED |
| BE-03 | Backend Core Foundation & Real Infrastructure | COMPLETED (PO review → BE-03.1) |
| BE-03.1 | Foundation Hardening & Final Review | COMPLETED |
| BE-04 | YOLO Inference Engine Implementation & Functional Testing | COMPLETED (ACCEPTED, D01–D04) |
| BE-05 | Database Schema Implementation & Frontend-Driven API Design | COMPLETED (ACCEPTED qua prompt BE-06) |
| BE-06 | Demo Authentication & Master Data | COMPLETED (ACCEPTED qua prompt BE-07) |
| BE-07 | AI Detection & Monitoring | COMPLETED (ACCEPTED qua prompt BE-08) |
| BE-08 | Business Modules | IN_REVIEW |
| BE-09 | Frontend Integration | IN_REVIEW |
| BE-10A | Final Bug Fixes & Integration Closure | IN_REVIEW |
| BE-10A.1 | Historical Detection & Demo Data Support | IN_REVIEW |
| BE-10 | E2E Testing & Deployment | NOT_STARTED |

## Chi tiết

### BE-00 — Existing Codebase Audit

- **Objective:** Audit read-only codebase copy từ dự án cũ.
- **Prerequisites:** Không.
- **Scope:** Toàn bộ file hiện có; không sửa code.
- **Deliverables:** Báo cáo 38 findings (AUD-001 → AUD-038), file disposition matrix, remediation plan.
- **Quality gate:** Repository không thay đổi (checksum trước/sau).
- **Current status:** COMPLETED (Execution Gate PASS).

### BE-01 — Repository Hygiene & Dependencies

- **Objective:** Chuẩn hóa `.gitignore`, dependencies, tooling.
- **Prerequisites:** BE-00.
- **Scope:** `.gitignore`, `pyproject.toml`, `uv.lock`, `.venv`.
- **Deliverables:** 9 runtime + 6 dev dependencies, `uv.lock` (48 packages), cấu hình Ruff/Mypy, static baseline (Ruff 7, Mypy 12), quan sát AUD-039 → AUD-045.
- **Quality gate:** `uv lock --check`, `uv pip check`, smoke import PASS; source không đổi.
- **Current status:** COMPLETED (Execution Gate PASS 20/20; Backend Readiness Gate FAIL như dự kiến).

### BE-02 — Architecture & Coding Rules

- **Objective:** Kiến trúc nền tảng và quy chuẩn phát triển.
- **Prerequisites:** BE-01.
- **Scope:** `AGENTS.md`, `docs/architecture/*`, package foundation tối thiểu trong `src/`.
- **Deliverables:** AGENTS.md, ARCHITECTURE.md, ADR.md, PROJECT_STRUCTURE.md, DEVELOPMENT_ROADMAP.md, 7 file `__init__.py` chỉ có docstring.
- **Quality gate:** Tài liệu nhất quán; source cũ, `pyproject.toml`, `uv.lock`, `best.pt` không đổi.
- **Current status:** COMPLETED (PO đã review và chuyển sang BE-03).

### BE-03 — Backend Core Foundation & Real Infrastructure

- **Objective:** Backend khởi động được và kết nối hạ tầng thật (PostgreSQL, MinIO) với nền tảng settings, database, Alembic, storage, response/exception, logging, request ID, Docker, test.
- **Prerequisites:** BE-02; PO phê duyệt dependency `minio`.
- **Scope:** `configs/*`, `alembic/*`, `alembic.ini`, `src/` (core, api, db, infrastructure/storage), `tests/`, `Dockerfile`, `compose.yaml`, `.dockerignore`, `docker/backend-entrypoint.sh`, `.env.example`, `pytest.ini`, `pyproject.toml`, `uv.lock`, `README.md`, `docs/`. Preliminary frontend contract audit (read-only).
- **Deliverables:** `create_app()` + `src.main:app`; `/health/live`, `/health/ready`, `/api/v1/info`, `/docs`, `/redoc`, `/openapi.json`; Database (no auto-commit) + Alembic baseline; MinIO adapter + bootstrap; error body tương thích frontend ([docs/api/RESPONSE_STANDARD.md](../api/RESPONSE_STANDARD.md)); Loguru + request ID; Docker image non-root + Compose; 150 tests (unit, mocked, real PostgreSQL, real MinIO, real HTTP, Docker).
- **Resolved:** AUD-001, AUD-002, AUD-004 và các findings foundation liên quan (xem báo cáo BE-03).
- **Quality gate:** `uv lock --check`, `uv pip check`, `ruff check`, `ruff format --check`, `mypy` (strict), `pytest -m ""` PASS.
- **Current status:** COMPLETED (PO review; các findings AUD-046 → AUD-059 xử lý tại BE-03.1).

### BE-03.1 — Foundation Hardening & Final Review

- **Objective:** Xử lý findings review BE-03 (AUD-046 → AUD-059) và ghi nhận quyết định PO D01–D05 trước khi sang BE-04.
- **Prerequisites:** BE-03.
- **Scope:** storage bootstrap non-destructive (AUD-054), storage concurrency/cancellation (AUD-055), Alembic baseline validation (AUD-056), test isolation (AUD-057), streaming cleanup (AUD-058), AC review + test bổ sung (AUD-059), readiness không lộ tên bucket, Swagger/ReDoc theo môi trường (`API_DOCS_ENABLED`); tài liệu: ADR (D01–D04, ADR-025 → ACCEPTED, ADR-030 mới), AGENTS.md, RESPONSE_STANDARD.md, ARCHITECTURE.md, README (rotation credentials, cảnh báo persistent volume, lệnh test đầy đủ).
- **Không thuộc phạm vi:** dependency mới, authentication, business schema/endpoints, load model, thay đổi development credentials/volumes.
- **Deliverables:** 194 tests (unit 106, mocked 30, real PostgreSQL 14, real MinIO 33, real HTTP 7, Docker 4); coverage 95%.
- **Quality gate:** như BE-03.
- **Current status:** IN_REVIEW.

### BE-04 — YOLO Inference Engine Implementation & Functional Testing

- **Objective:** Inference engine thực tế, tái sử dụng được cho business services (prompt BE-04 thay thế "YOLO Model Validation").
- **Quyết định PO:** model đã được train/validate/test trong giai đoạn training; BE-04 chỉ triển khai và kiểm thử chức năng — **không** đánh giá accuracy, **không** benchmark, **không** tối ưu/export/train.
- **Prerequisites:** BE-03.1; PO phê duyệt `torch`, `ultralytics`, `pillow`, `torchvision`.
- **Scope:** AUD-028, AUD-029; ADR-016, ADR-017. Không HTTP endpoint, không business schema, không lưu DB/MinIO.
- **Deliverables:** `src/infrastructure/inference/` (validation, engine, schemas, rendering, exceptions); `scripts/model_validation/validate_inference.py`; outputs `artifacts/be04/` (git-ignored) trên 10 ảnh `datasets/test/images/`; [docs/ai/INFERENCE_ENGINE.md](../ai/INFERENCE_ENGINE.md); tests unit/mocked/real_model.
- **Quyết định PO (review BE-04):** D01 `httpx2` ACCEPTED như transitive; D02 license Ultralytics chưa review — không tuyên bố compliance; D03 image size ACCEPTED, model mount + OpenCV tại BE-07; D04 giữ tham số inference.
- **Còn mở:** license Ultralytics (D02); lưu trữ/phân phối model (checkpoint vẫn git-ignored). Container inference (thư viện hệ thống cho OpenCV, mount model) đã làm ở BE-07.
- **Quality gate:** Mọi kết luận có evidence; không tuyên bố accuracy/hiệu năng.
- **Current status:** COMPLETED (ACCEPTED).

### BE-05 — Database Schema Implementation & Frontend-Driven API Design

- **Objective:** Chốt frontend contract chi tiết, ERD và API nghiệp vụ; triển khai ORM + business migration.
- **Prerequisites:** BE-03 (preliminary frontend audit), BE-04 (output model cho thiết kế detection).
- **Scope:** Audit `bc15102_fe` (chỉ đọc); `src/db/models/`; migration `alembic/versions/20261219_409f024fc5ef_business_schema.py`; tests schema; `docs/api/`, `docs/architecture/DATABASE_DESIGN.md`, `DATA_DICTIONARY.md`. Không business endpoint, không authentication, không tích hợp AI vào lifecycle.
- **Deliverables:** 19 bảng ORM (SQLAlchemy 2.x typed), migration đã kiểm chứng trên test DB, [DATABASE_DESIGN.md](DATABASE_DESIGN.md), [DATA_DICTIONARY.md](DATA_DICTIONARY.md), [API_SPECIFICATION.md](../api/API_SPECIFICATION.md), [FRONTEND_BACKEND_MAPPING.md](../api/FRONTEND_BACKEND_MAPPING.md), [DETECTION_WORKFLOW.md](../api/DETECTION_WORKFLOW.md); danh sách owner decisions OD-01…OD-15.
- **Quyết định PO (cùng prompt BE-06):** OD-01…OD-15 (ADR.md, FRONTEND_BACKEND_MAPPING §4); OD-09/OD-12 dẫn tới migration sửa `7c3e91d2a4b6` ở BE-06 (không viết lại `409f024fc5ef`).
- **Quality gate:** PO phê duyệt.
- **Current status:** COMPLETED (ACCEPTED — PO ban hành BE-06 kèm quyết định OD).

### BE-06 — Demo Authentication & Master Data

- **Objective:** Demo Authentication (ADR-012, ADR-028, ADR-029) và dữ liệu nền (vùng, trang trại, lô, trạm).
- **Prerequisites:** BE-05.
- **Scope (đã làm):** migration sửa `7c3e91d2a4b6` (OD-09, OD-12; apply lên test DB và development DB sau backup — OD-14); `src/core/security.py`, `src/core/ids.py`; module `auth` (login/me/logout, session trong bộ nhớ, giới hạn đăng nhập sai), `users` (chỉ đọc users/roles), `farms` (vùng, vườn, ảnh minh họa), `plots`, `stations` (trạm, cấu hình, phiên bẫy: danh sách, mở/thay, đóng); lệnh seed tường minh `scripts/seed_demo.py`; settings/`.env.example`/`compose.yaml` cho tài khoản demo; tests unit, TestClient, PostgreSQL thật, uvicorn thật; cập nhật tài liệu.
- **Không làm:** detection, AI lifecycle, monitoring, alerts, journals, reports, notifications API, đồng bộ thiết bị, thay đổi frontend.
- **Còn mở:** các mục ADAPT của frontend (BE-09). OD-16 đã được PO quyết định ở BE-07 (D01).
- **Quality gate:** PO phê duyệt.
- **Current status:** COMPLETED (ACCEPTED — PO ban hành BE-07 kèm quyết định D01–D10).

### BE-07 — AI Detection & Monitoring

- **Objective:** Upload ảnh bẫy, inference thật, lưu kết quả, monitoring.
- **Prerequisites:** BE-04, BE-05, BE-06.
- **Quyết định PO (prompt BE-07):** D01 (OD-16) chỉ ADMIN đổi ngưỡng, TECHNICIAN đổi cấu hình/lịch chụp trạm của mình, cài đặt chung chỉ ADMIN — API settings ở BE-08; D02 giữ `station:sync`, không đồng bộ ESP32/telemetry giả; D03 proxy ảnh qua backend bằng token ký ngắn hạn, không lộ MinIO; D04 nhập 10 ảnh thật `datasets/test/images` bằng lệnh tường minh; D05 chống trùng theo `(trap_session_id, sha256)`; D06 thêm `python-multipart`; D07 monitoring tính từ detection đã lưu (không bảng `monitoring_records`); D08 chỉ discard thủ công; D09 chưa có alert engine (BE-08); D10 bỏ DB user/URL khỏi log khởi động, giữ backup BE-06 trong thư mục git-ignored.
- **Scope (đã làm):** AI lifecycle (`AI_ENABLED`, engine nạp một lần trong lifespan, readiness `ai`); `python-multipart==0.0.37`; module `images` (token HMAC-SHA256, `GET /api/v1/images/{token}`), `detections` (samples, analyze multipart, confirm, discard, list, detail, `GET /stations/{id}/images`), `monitoring` (summary, trend, records, stats, plots, activities); lệnh `scripts/import_sample_images.py`; Docker runtime (thư viện hệ thống cho OpenCV, mount model read-only); tests unit/mocked/PostgreSQL+MinIO+model thật/fault injection/uvicorn thật/Docker; tài liệu.
- **Không làm:** alert engine, journals, reports, notifications, settings API, đồng bộ thiết bị, thay đổi frontend, đánh giá/benchmark model.
- **Current status:** COMPLETED (ACCEPTED — PO ban hành BE-08 kèm quyết định D01–D09).

### BE-08 — Business Modules

- **Objective:** Alerts, nhật ký, bảo trì, báo cáo, cài đặt, thông báo theo contract BE-05.
- **Prerequisites:** BE-05, BE-06, BE-07.
- **Quyết định PO (prompt BE-08):** D01 ADR-017 ACCEPTED (inference in-process); D02 chỉ ADMIN đổi ngưỡng/cài đặt chung/lịch chung, TECHNICIAN đổi cấu hình/lịch chụp trạm và quản lý bảo trì; D03 giữ ngưỡng DEMO_DEFAULT 0/3/5/7 từ PostgreSQL; D04 cảnh báo chỉ từ `VERIFIED`/`ADJUSTED`, không tự đóng, không trùng; D05 đọc thông báo theo tài khoản; D06 ảnh đính kèm MinIO private; D07 báo cáo từ dữ liệu thật, định dạng frontend hỗ trợ; D08 giữ 2 detection VERIFIED của BE-07 trên dev, không sinh cảnh báo lịch sử; D09 giữ `AI_ENABLED=true` trên dev, hoàn thiện `latestRecord`/`latestImage`, hoãn đối soát orphan.
- **Scope (đã làm):** module `settings`, `notifications`, `attachments`, `alerts` (engine trong transaction xác nhận + quản lý), `journals` (gồm thay tấm bẫy qua phiên bẫy), `maintenance`, `reports` (CSV UTF-8 lưu MinIO, tải có xác thực); `latestRecord`/`latestImage`/`hasCurrentData` cho snapshot trạm; activity cho mọi thao tác nghiệp vụ; phạm vi token ảnh `attachments/`; không migration, không dependency mới; tests unit, PostgreSQL + MinIO thật (gồm đồng thời và fault injection), luồng nghiệp vụ với model thật qua uvicorn, Docker; [FRONTEND_INTEGRATION_CHECKLIST.md](../api/FRONTEND_INTEGRATION_CHECKLIST.md); tài liệu.
- **Không làm:** sửa frontend, đồng bộ thiết bị vật lý (STA-08), đối soát cảnh báo lịch sử/orphan object, production authentication, PDF/XLSX, deploy public, đánh giá/benchmark model.
- **Current status:** IN_REVIEW.

### BE-09 — Frontend Integration

- **Objective:** Chuyển frontend từ mock sang API thật.
- **Prerequisites:** BE-06 → BE-08.
- **Đầu vào:** [FRONTEND_INTEGRATION_CHECKLIST.md](../api/FRONTEND_INTEGRATION_CHECKLIST.md) (78 phương thức: 51 READY, 16 cần sửa frontend, 11 DEFERRED, 0 blocker).
- **Quyết định PO (prompt BE-09):**
  - D01: backend là nguồn sự thật.
  - D02: chế độ API không fallback mock, không giả thành công.
  - D03: chỉ demo auth.
  - D04: quyền lấy từ backend.
  - D05: mỗi trạm một đợt cảnh báo.
  - D06: backend quyết định vòng đời.
  - D07: ẩn 11 phương thức hoãn.
  - D08: báo cáo xem trước và CSV thật.
  - D09: giữ dữ liệu dev.
  - D10: chỉ chạy cục bộ.
- **Scope (đã làm, chỉ ở frontend `bc15102_fe`):**
  - HTTP client mới: timeout/abort, FormData, blob, chuẩn hóa lỗi kèm `requestId`.
  - Auth xác minh qua `/auth/me`; RBAC theo `role.permissions`.
  - Bỏ mật khẩu hardcode.
  - 84 phương thức (78 + TRAP-01/02, JRN-06/07, RPT-06, NTF-04): 73 tích hợp, 11 ẩn.
  - Nhận diện thật: mẫu hoặc tải ảnh gốc, duplicate, hiệu chỉnh, hủy nháp.
  - Hiển thị null và "Chưa có dữ liệu".
  - Vitest 18 test; kiểm thử trình duyệt thật 13/13 và hợp đồng API 66/66 trên stack `agriguard-test` với model thật.
  - Tài liệu `docs/FRONTEND_INTEGRATION_REPORT.md`, `docs/LOCAL_DEMO_GUIDE.md`; bằng chứng `artifacts/be09/`.
- **Lỗi đã sửa (frontend):**
  - BE09-FE-001: thiếu `source:"MODEL"` khi xác nhận box.
  - BE09-FE-002: thời điểm thay bẫy mặc định sớm hơn phiên hiện tại.
  - BE09-FE-003: ảnh vườn gửi data URL.
- **Backend:**
  - Không thay đổi mã nguồn (188 file trùng checksum), không có migration mới.
  - Regression 584 passed (bằng baseline); ruff, mypy và `alembic check` sạch.
  - CSDL dev không thay đổi.
- **Ghi nhận cho PO:** expose `Content-Disposition` qua CORS; bắt buộc `source` cho box — đã làm ở BE-10A.
- **Không làm:** triển khai công khai, đổi `.env.production` của frontend (vẫn là mock), đối soát hoặc tạo cảnh báo cho 2 detection lịch sử, đánh giá model.
- **Current status:** IN_REVIEW.

### BE-10A — Final Bug Fixes & Integration Closure

- **Objective:** đóng các ghi nhận BE-09 (AC-69, AC-81, AC-99 PARTIAL) và hai ghi nhận cho PO trước BE-10.
- **Prerequisites:** BE-09.
- **Backend (không migration, không endpoint mới, không đổi phụ thuộc):**
  - FIX-01 (P0): `BoundingBoxInput.source` bắt buộc; box `MODEL` phải thuộc đúng detection, không trùng, không đổi tọa độ/confidence/nhãn; box `MANUAL` không dùng `id` box model. Yêu cầu sai không đổi trạng thái; gửi lại y hệt vẫn `unchanged`.
  - FIX-02 (P1): CORS `expose_headers` thêm `Content-Disposition` (không wildcard, không mở rộng origin).
  - Test mới: hợp đồng `source` trên inference thật; nhật ký thay bẫy sau ảnh mới; CORS download cross-origin; helper `tests/browser_stack.py` cho stack trình duyệt cô lập.
- **Frontend:**
  - FIX-03: nhật ký `TRAP_REPLACEMENT` dùng thời điểm bấm Lưu (**đồng hồ trình duyệt**, không phải giờ máy chủ), kiểm tra phía client sau bắt đầu phiên và sau ảnh mới nhất; nhật ký đã khóa gửi đúng thời điểm đã lưu.
  - FIX-02: tên tệp RPT-06 lấy từ `Content-Disposition` (`filename*`), dự phòng `report.file.fileName`.
  - FIX-07: `playwright@1.55.1` (devDependency, ghim chính xác) và lệnh `npm run e2e:*`.
- **Tài liệu:** ARCHITECTURE/ADR không còn ghi access key ID của MinIO (FIX-06).
- **Bằng chứng:** `bc15102_fe/artifacts/be10a/` (báo cáo `BE10A_FINAL_REPORT.md`).
- **Không làm:** triển khai công khai, đổi `.env.production`, rotate credential, sửa `.env`, viết lại lịch sử Git.
- **Current status:** IN_REVIEW (chờ PO).

### BE-10A.1 — Historical Detection & Demo Data Support

- **Objective:** cho phép nhập quan sát với thời điểm quan sát trong quá khứ phục vụ demo (lỗi "Không có phiên bẫy của trạm chứa thời điểm chụp này." ở CP-01 ngày 17/12), không tạo phiên thủ công, dùng lại được cùng ảnh, chế độ thường giữ nguyên.
- **Prerequisites:** BE-10A.
- **Backend:** migration `951482655c72` (`trap_sessions.origin`, `DEMO_OBSERVATION`, unique index một phần); cấu hình `DEMO_HISTORICAL_OBSERVATIONS_ENABLED` (mặc định tắt, từ chối production); tự tạo phiên `DEMO_HISTORICAL` đã đóng theo ngày địa phương dưới khóa trạm, cùng transaction; định danh trùng `(station, capturedAt, sha256)`; DET-02 trả `trapSession`; `MonitoringRecord.capturedAtSource`; `AppSettings.demoHistoricalObservations`; ghi chú DEMO trong báo cáo; hoàn tác phiên không mở lại phiên DEMO. Chi tiết: DETECTION_WORKFLOW §10.
- **Frontend:** nhãn "Thời điểm quan sát" + "Chế độ DEMO", ô nhập theo giờ Việt Nam, thông tin phiên, đặt lại thời điểm sau mỗi lần; giám sát gắn thẻ DEMO, đổi "Cuối phiên" → "Cao nhất trong phiên".
- **Bằng chứng:** `bc15102_fe/artifacts/be10a1/` (báo cáo `BE10A1_FINAL_REPORT.md`).
- **Dev:** backup `backups/dev_before_be10a1.dump`, upgrade `951482655c72`, 3 quan sát lịch sử xác minh (giữ lại).
- **Current status:** IN_REVIEW (chờ PO).

### BE-10 — E2E Testing & Deployment

- **Objective:** E2E test, triển khai demo HTTPS (backend và MinIO public endpoint), vận hành.
- **Prerequisites:** BE-09, BE-10A (PO chấp nhận).
- **Current status:** NOT_STARTED.

## Ánh xạ roadmap cũ → mới

| Roadmap cũ (BE-02) | Roadmap mới |
|---|---|
| BE-00, BE-01, BE-02 | Giữ nguyên |
| BE-03 Settings Foundation | BE-03 |
| BE-04 Database Foundation | BE-03 |
| BE-05 Alembic Foundation | BE-03 (migration nghiệp vụ: BE-05/BE-06) |
| BE-06 API Response Foundation | BE-03 (pagination: BE-05) |
| BE-07 Exception Foundation | BE-03 |
| BE-08 Logging Foundation | BE-03 |
| BE-09 FastAPI Application | BE-03 |
| BE-10 Testing Infrastructure | BE-03 |
| BE-11 Docker Infrastructure | BE-03 (HTTPS/public: BE-10) |
| BE-12 YOLO Model Validation | BE-04 |
| BE-13 Foundation Quality Gate | BE-03 (quality gates toàn repo PASS) |
| BE-14 Frontend Contract Audit | BE-03 (sơ bộ) + BE-05 (chi tiết) |
| BE-15 Database & API Design | BE-05 |
| Sau BE-15: Demo Authentication | BE-06 |
| Farms, Monitoring Stations (master data) | BE-06 |
| Trap Images, AI Detection, Pest Monitoring, Dashboard | BE-07 |
| Alerts, Farm Journals, Reports | BE-08 |
| Frontend Integration | BE-09 |
| End-to-end Testing, Demo Deployment | BE-10 |
