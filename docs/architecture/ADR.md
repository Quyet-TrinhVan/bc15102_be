# Architecture Decision Records — AgriGuard AI Backend

Tài liệu này ghi nhận các quyết định kiến trúc (ADR) của backend `bc15102_be` cho giai đoạn **demo có khả năng hoạt động thực tế**.

- Nguồn quyết định: Project Owner (PO), xác nhận tại BE-02; cập nhật tại BE-03 (ADR-015 → ACCEPTED theo quyết định PO; kết quả kiểm chứng thực tế được ghi trong từng ADR); cập nhật tại BE-03.1 theo quyết định PO D01–D05 (xem mục *Quyết định PO tại BE-03.1* bên dưới); BE-05 ghi nhận quyết định PO tại BE-04 (D01–D04, mục *Quyết định PO tại BE-04*) và bổ sung kết quả kiểm chứng thiết kế database/API — **không** thay đổi decision hay status của ADR nào. BE-08 chuyển ADR-017 sang **ACCEPTED** theo quyết định PO D01 (prompt BE-08) và ghi nhận D01–D09 (mục *Quyết định PO tại BE-08*).
- Số hiệu task theo **roadmap mới BE-00 → BE-10** (xem [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md), có bảng ánh xạ từ roadmap cũ BE-03 → BE-15).
- Tài liệu liên quan: [ARCHITECTURE.md](ARCHITECTURE.md), [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md), [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md), [AGENTS.md](../../AGENTS.md).
- Coding agent **không được tự thay đổi** ADR. Nếu một ADR không khả thi, ghi nhận blocker, đề xuất phương án thay thế và chờ PO quyết định.

## Quy ước trạng thái

| Status | Ý nghĩa |
|---|---|
| ACCEPTED | PO đã quyết định và trạng thái repository hiện tại không mâu thuẫn với quyết định. Có thể vẫn còn các mục *validation* cần kiểm chứng ở task sau mà không làm thay đổi quyết định. |
| PROPOSED | Định hướng của PO, nhưng tính khả thi hoặc chi tiết phụ thuộc vào dữ kiện chưa kiểm chứng (frontend contract, model, hạ tầng, dependency chưa được phê duyệt). Sẽ chuyển ACCEPTED/SUPERSEDED sau task kiểm chứng. |
| DEFERRED | Quyết định được hoãn có chủ đích; không triển khai trong giai đoạn hiện tại. |
| SUPERSEDED | Quyết định bị thay thế bởi ADR khác (ghi rõ ADR thay thế). Hiện chưa có ADR nào ở trạng thái này. |

## Tổng hợp

| ADR | Title | Status | Kiểm chứng tại |
|---|---|---|---|
| ADR-001 | Python 3.12 | ACCEPTED | BE-01, BE-03 (image `python:3.12.13-slim-bookworm`) — VERIFIED |
| ADR-002 | uv là package manager duy nhất | ACCEPTED | BE-01, BE-03 (Dockerfile dùng `uv sync --locked --no-dev`) — VERIFIED |
| ADR-003 | Một `.venv` duy nhất | ACCEPTED | BE-01 — VERIFIED |
| ADR-004 | FastAPI | ACCEPTED | BE-03 (application khởi động thật) — VERIFIED |
| ADR-005 | Modular Monolith | ACCEPTED | BE-05 (danh sách module), BE-08 |
| ADR-006 | PostgreSQL | ACCEPTED | BE-03 (PostgreSQL 16.14 thật, container) — VERIFIED |
| ADR-007 | SQLAlchemy Async | ACCEPTED | BE-03 (2.1.10 runtime với PostgreSQL thật) — VERIFIED |
| ADR-008 | asyncpg | ACCEPTED | BE-03 — VERIFIED (không import trực tiếp; không cần `asyncpg-stubs`) |
| ADR-009 | Alembic | ACCEPTED | BE-03 (online/offline/downgrade/check thật) — VERIFIED; BE-05 (business migration `409f024fc5ef`: fresh/baseline upgrade, downgrade, re-upgrade, `alembic check` trên test DB) — VERIFIED; BE-06 (corrective `7c3e91d2a4b6` trên test DB + development DB sau backup, OD-14) — VERIFIED |
| ADR-010 | Explicit transaction management | ACCEPTED | BE-03 (commit/rollback/no auto-commit trên PostgreSQL thật) — VERIFIED |
| ADR-011 | Pydantic Settings v2 | ACCEPTED | BE-03 — VERIFIED |
| ADR-012 | Demo Authentication | ACCEPTED | BE-05 (contract); BE-06 (login/me/logout, TTL, remember, giới hạn đăng nhập sai, tắt ở production — unit, TestClient, PostgreSQL thật, uvicorn thật) — VERIFIED |
| ADR-013 | Production password hashing deferred | DEFERRED | Sau giai đoạn demo |
| ADR-014 | Simple Role-based Authorization | ACCEPTED | BE-06 (ma trận tĩnh theo vai trò PO mô tả, `require_permission` trên mọi endpoint ghi; 401/403 kiểm chứng qua TestClient và uvicorn thật) — VERIFIED; OD-16 đã quyết định (D01 BE-07, D02 BE-08); BE-08 (permission trên ALT/JRN/STA-12/13/RPT/SET, 401/403 qua PostgreSQL thật và uvicorn) — VERIFIED |
| ADR-015 | MinIO | ACCEPTED | BE-03 (MinIO thật, bucket private, presigned URL) — VERIFIED; BE-03.1 (bootstrap non-destructive, concurrency limit thật) — VERIFIED; BE-08 (ảnh đính kèm `attachments/` + tệp báo cáo bucket `reports`, compensation khi DB lỗi) — VERIFIED |
| ADR-016 | Ultralytics YOLO | ACCEPTED | BE-04 — VERIFIED (load an toàn + inference CPU thật trên 10 ảnh); license: chờ PO xác nhận |
| ADR-017 | In-process inference service | ACCEPTED | BE-04 (engine-level VERIFIED), BE-07 (tích hợp application VERIFIED); ACCEPTED tại BE-08 theo quyết định PO D01; BE-08 (luồng nghiệp vụ đầy đủ với model thật qua uvicorn và Docker) — VERIFIED |
| ADR-018 | Không Redis | ACCEPTED | BE-03 — VERIFIED (không dependency/setting Redis) |
| ADR-019 | Không Celery | ACCEPTED | BE-03 — VERIFIED |
| ADR-020 | Loguru, colored console logging | ACCEPTED | BE-03 — VERIFIED |
| ADR-021 | Ruff | ACCEPTED | BE-03 (0 findings toàn repo) — VERIFIED |
| ADR-022 | Mypy strict | ACCEPTED | BE-03 (`configs`, `src`, `tests`, `alembic`) — VERIFIED |
| ADR-023 | Pytest | ACCEPTED | BE-03 — VERIFIED |
| ADR-024 | API prefix `/api/v1` | ACCEPTED | BE-03 (khớp base URL mặc định của frontend) — VERIFIED |
| ADR-025 | Docker Compose | ACCEPTED | BE-03, BE-03.1 (D04) — VERIFIED; HTTPS/public deployment: BE-10 |
| ADR-026 | UTC datetime storage | ACCEPTED | BE-03 (timestamptz round-trip) — VERIFIED; BE-05 (mọi cột thời gian business là `timestamptz`) — VERIFIED |
| ADR-027 | Asia/Ho_Chi_Minh display timezone | ACCEPTED | BE-03 (`/api/v1/info`) — VERIFIED; BE-05 |
| ADR-028 | In-memory demo session | ACCEPTED | BE-06 (TTL tuyệt đối, giới hạn số session, logout, mất session khi restart — uvicorn thật) — VERIFIED |
| ADR-029 | Replaceable authentication module | ACCEPTED | BE-06 (module farms/plots/stations chỉ dùng `src.core.security`; không import `src.modules.auth`) — VERIFIED |
| ADR-030 | API response conventions | ACCEPTED | BE-03.1 (D02) — VERIFIED với implementation hiện tại; BE-05 (business endpoints) |

---

## Quyết định PO tại BE-03.1

| Mã | Finding | Quyết định | Ảnh hưởng ADR |
|---|---|---|---|
| D01 | AUD-046 | ACCEPTED: cho phép `argon2-cffi`, `argon2-cffi-bindings`, `pycryptodome` và các transitive dependency khác của MinIO SDK. **Không** dùng chúng để mở rộng authentication. | ADR-013 giữ DEFERRED; ADR-015 |
| D02 | AUD-047 | ACCEPTED: success response trả raw object; danh sách trả raw JSON array; field camelCase; enum UPPER_CASE; DELETE thành công trả 204; error envelope có `detail` và `errors`. | ADR-030 (mới) |
| D03 | AUD-048 | DEFERRED tới BE-05/BE-06, chỉ ghi nhận định hướng (không triển khai). | ADR-012, ADR-014 |
| D04 | AUD-049 | Đánh giá lại ADR-025 với bằng chứng runtime. | ADR-025 → ACCEPTED |
| D05 | AUD-050 | Giữ nguyên development credentials và volumes; README có hướng dẫn rotation và cảnh báo persistent volume. | — |

## Quyết định PO tại BE-04 (ghi nhận tại BE-05)

| Mã | Nội dung | Quyết định | Ảnh hưởng ADR |
|---|---|---|---|
| D01 | `httpx2` (transitive của Ultralytics, AUD-039) | ACCEPTED như transitive dependency; không override; TestClient có thể dùng `httpx2`. Không dùng trực tiếp trong code ứng dụng. | ADR-016 |
| D02 | License Ultralytics | Chưa review xong; **không** tuyên bố compliance. | ADR-016 (validation còn mở) |
| D03 | Docker image size | ACCEPTED; mount model và OpenCV runtime (libGL) xử lý tại BE-07. | ADR-017, ADR-025 |
| D04 | Inference parameters | Giữ `device=cpu`, `imgsz=640`, `conf=0.25`, `iou=0.7`, `max_det=300`, class `0: ray_chong_canh`. | ADR-016, ADR-017 |

## Quyết định PO tại BE-06 (Owner decisions OD-01..OD-15)

Ban hành cùng prompt BE-06. Chi tiết và nơi áp dụng: [FRONTEND_BACKEND_MAPPING.md §4](../api/FRONTEND_BACKEND_MAPPING.md#4-owner-decisions-od).

| Mã | Quyết định | Ảnh hưởng ADR |
|---|---|---|
| OD-01 | Bỏ mật khẩu hardcode của frontend ở BE-09 | ADR-012 |
| OD-02 | 3 tài khoản ADMIN/FARMER/TECHNICIAN; không phân quyền theo vườn | ADR-012, ADR-014 |
| OD-03 | 10 ảnh thật cục bộ làm mẫu (BE-07) | ADR-016 |
| OD-04 | Hoãn đồng bộ thiết bị vật lý | — |
| OD-05 | Ngưỡng DEMO_DEFAULT 0/3/5/7 cấu hình được | — |
| OD-06 | Giữ đính kèm (BE-08) | ADR-015 |
| OD-07 | Hoãn upload ảnh vườn; giữ illustration | — |
| OD-08 | Vùng trồng lấy từ PostgreSQL | ADR-006 |
| OD-09 | Trạng thái đọc thông báo theo tài khoản demo (BE-08) | ADR-009 (migration sửa) |
| OD-10 | Proxy ảnh qua backend, token ký ngắn hạn (BE-07) | ADR-015 (presigned không dùng cho trình duyệt) |
| OD-11 | Bỏ bản nháp detection thủ công; không lịch dọn | ADR-017 |
| OD-12 | Ảnh trùng theo phiên bẫy; migration sửa, không viết lại `409f024fc5ef` | ADR-009 |
| OD-13 | `python-multipart` tại BE-07 | — |
| OD-14 | Cho phép migration development DB sau kiểm tra an toàn | ADR-009 |
| OD-15 | Thay đổi frontend chấp thuận nguyên tắc, làm ở BE-09 | ADR-030 |

### Quyết định PO tại BE-07 (D01–D10)

Ban hành cùng prompt BE-07. Không thay đổi status của ADR nào; ADR-017 vẫn PROPOSED (evidence tích hợp ghi ở ADR-017, chờ PO quyết định).

| Mã | Quyết định | Ảnh hưởng ADR | Trạng thái triển khai |
|---|---|---|---|
| D01 (OD-16) | Chỉ ADMIN đổi ngưỡng; TECHNICIAN đổi cấu hình và lịch chụp trạm của mình; cài đặt chung chỉ ADMIN | ADR-014 | IMPLEMENTED (BE-08) |
| D02 | Giữ quyền `station:sync`; không đồng bộ ESP32, không telemetry giả | — | IMPLEMENTED (không endpoint sync; upload không cập nhật `last_sync_at`/`sync_status`) |
| D03 | Ảnh qua proxy backend với token ký ngắn hạn; không expose MinIO | ADR-015 | IMPLEMENTED |
| D04 | 10 ảnh thật `datasets/test/images` nhập vào MinIO bằng lệnh tường minh; không dùng artifact BE-04 | ADR-016 | IMPLEMENTED |
| D05 | Chống trùng theo `(trap_session_id, sha256)`; không viết lại migration | ADR-009 | IMPLEMENTED |
| D06 | Thêm `python-multipart` qua uv | — | IMPLEMENTED (0.0.37) |
| D07 | Monitoring tính từ detection đã lưu; không bảng `monitoring_records` | ADR-009 | IMPLEMENTED |
| D08 | Chỉ discard thủ công; không lịch dọn | ADR-017 | IMPLEMENTED |
| D09 | Không alert engine ở BE-07 | — | IMPLEMENTED ở BE-08 (alert engine) |
| D10 | Bỏ DB user/URL khỏi log khởi động; giữ backup BE-06 trong thư mục git-ignored, quyền hạn chế | ADR-020 | IMPLEMENTED |

D01 và D09 của BE-07 được hoàn tất ở BE-08 (API settings; alert engine).

### Quyết định PO tại BE-08 (D01–D09)

Ban hành cùng prompt BE-08.

| Mã | Quyết định | Ảnh hưởng ADR | Trạng thái triển khai |
|---|---|---|---|
| D01 | ADR-017 (inference in-process) → ACCEPTED; không tách microservice, không Redis/Celery | ADR-017, ADR-018, ADR-019 | ACCEPTED (status ADR-017 đã cập nhật) |
| D02 | Chỉ ADMIN đổi ngưỡng cảnh báo, cài đặt chung (gồm tùy chọn thông báo) và lịch chụp chung; TECHNICIAN đổi cấu hình và lịch chụp của trạm, quản lý bảo trì; không mở rộng permission | ADR-014 | IMPLEMENTED (SET-02/03 `settings:thresholds`, SET-04 `settings:schedule`, STA-07 `station:write`, STA-12/13 `maintenance:write`) |
| D03 | Giữ ngưỡng DEMO_DEFAULT 0/3/5/7, đọc từ PostgreSQL, không hardcode, không tuyên bố đã kiểm chứng khoa học | — | IMPLEMENTED (cấu hình không hợp lệ → 503, không fallback; disclaimer trong `/settings`, báo cáo) |
| D04 | Cảnh báo chỉ từ quan sát `VERIFIED`/`ADJUSTED`; không từ `PENDING`/`REJECTED`; không tự đóng; không trùng | — | IMPLEMENTED (alert engine trong transaction confirm, episode một cảnh báo mở/trạm, khóa hàng trạm; DETECTION_WORKFLOW §9.2) |
| D05 | Trạng thái đọc thông báo theo tài khoản demo (`notification_reads`); không bảng users | ADR-012 | IMPLEMENTED |
| D06 | Ảnh đính kèm lưu MinIO private; DB chỉ metadata | ADR-015 | IMPLEMENTED (phạm vi token ảnh riêng `attachments/`) |
| D07 | Báo cáo từ dữ liệu thật, định dạng frontend hỗ trợ; không file giả, không nội dung AI tự sinh | ADR-015 | IMPLEMENTED (CSV UTF-8 bằng thư viện chuẩn, không dependency mới; lưu bucket `reports`; tải có xác thực) |
| D08 | Giữ 2 detection `VERIFIED` của BE-07 trên dev; không tự sinh cảnh báo lịch sử; đối soát (nếu có) là lệnh tường minh, idempotent, dry-run, không chạy trên dev khi chưa yêu cầu | — | IMPLEMENTED (không đối soát; dev DB không đổi) |
| D09 | Giữ `AI_ENABLED=true` trên dev; hoàn thiện `latestRecord`/`latestImage`; hoãn đối soát orphan; dọn dẹp test chỉ trong phạm vi an toàn | ADR-017 | IMPLEMENTED (`latestRecord`/`latestImage`); đối soát orphan DEFERRED |

Không có migration ở BE-08: 20 bảng của BE-05/BE-06 đủ cho mọi module (key tệp báo cáo suy ra từ
`reports.id`/`code`; bảo trì không lưu người tạo — ghi trong activity).

## ADR-001 — Python 3.12

- **Status:** ACCEPTED
- **Context:** Repository có `.python-version = 3.12`; `.venv` dùng CPython 3.12.13 do uv quản lý.
- **Decision:** Dùng Python 3.12; `requires-python = ">=3.12,<3.13"`.
- **Rationale:** Hỗ trợ tốt bởi FastAPI, Pydantic v2, SQLAlchemy 2.x; codebase dùng `StrEnum`, `datetime.UTC` (≥ 3.11).
- **Alternatives:** 3.13 (chưa cần; cần kiểm chứng PyTorch/Ultralytics wheels).
- **Consequences:** Mọi dependency mới phải có wheel/hỗ trợ cho 3.12.
- **Validation:** Đã kiểm chứng ở BE-01 (lock `requires-python = "==3.12.*"`).

## ADR-002 — uv là package manager duy nhất

- **Status:** ACCEPTED
- **Context:** `.venv` được tạo bởi uv 0.11.7; BE-01 đã tạo `uv.lock`.
- **Decision:** Chỉ dùng uv (`uv add`, `uv lock`, `uv sync`, `uv run`). `pyproject.toml` + `uv.lock` là nguồn duy nhất quản lý dependencies.
- **Rationale:** Reproducibility, tốc độ, một công cụ duy nhất.
- **Alternatives:** pip + requirements.txt, Poetry, Pipenv — không dùng.
- **Consequences:** Không `pip install`; không tạo `requirements*.txt`; thay đổi dependency phải đi kèm cập nhật `uv.lock` và được PO phê duyệt.
- **Validation:** `uv lock --check`, `uv sync --locked --check`, `uv pip check` phải PASS sau mọi thay đổi dependency.

## ADR-003 — Một `.venv` duy nhất

- **Status:** ACCEPTED
- **Context:** Repository có đúng một `.venv` tại root.
- **Decision:** Không tạo virtual environment thứ hai (kể cả trong subfolder).
- **Rationale:** Tránh lệch dependency giữa môi trường.
- **Alternatives:** Nhiều env theo mục đích — không dùng.
- **Consequences:** Dev dependencies nằm trong dependency group `dev` của cùng `.venv`.
- **Validation:** `find . -name pyvenv.cfg -not -path './.git/*'` chỉ trả về `./.venv/pyvenv.cfg`.

## ADR-004 — FastAPI

- **Status:** ACCEPTED
- **Context:** Codebase hiện có exception handlers và response builder viết cho FastAPI/Starlette; FastAPI 0.168.3 + Starlette 1.10.0 đã được khóa.
- **Decision:** FastAPI là web framework; Uvicorn là ASGI server.
- **Rationale:** Typed request/response với Pydantic v2, OpenAPI tự động, async.
- **Alternatives:** Django REST Framework, Litestar — không dùng.
- **Consequences:** Router dùng typed schemas; OpenAPI phải được cập nhật cùng endpoint.
- **Validation:** BE-03: `src.main:create_app` khởi động thật bằng uvicorn (host và container). AUD-039: cảnh báo `httpx`/`TestClient` vẫn còn; được lọc đúng một message trong `pytest.ini` theo quyết định PO (giữ httpx).

## ADR-005 — Modular Monolith

- **Status:** ACCEPTED
- **Context:** Phạm vi demo, một team nhỏ, một deployable unit.
- **Decision:** Một ứng dụng FastAPI duy nhất, chia theo business modules trong `src/modules/<module>/` với ranh giới rõ ràng.
- **Rationale:** Đơn giản, dễ debug, đủ cho demo; vẫn có ranh giới module để tách sau nếu cần.
- **Alternatives:** Microservices — over-engineering cho demo.
- **Consequences:** Quy tắc dependency giữa module (xem PROJECT_STRUCTURE.md) là bắt buộc; danh sách module chỉ chốt tại BE-05.
- **Validation:** Không có circular imports (kiểm tra tĩnh khi thêm module).

## ADR-006 — PostgreSQL

- **Status:** ACCEPTED
- **Context:** Codebase hiện có cấu hình SQLAlchemy cho PostgreSQL (`postgresql+asyncpg`).
- **Decision:** PostgreSQL là database chính.
- **Rationale:** Ổn định, hỗ trợ tốt constraint, index, JSON, timestamptz.
- **Alternatives:** SQLite (không phù hợp cho demo đa người dùng), MySQL.
- **Consequences:** Phiên bản: `postgres:16.14-alpine` (pin digest trong `compose.yaml`).
- **Validation:** BE-03 — VERIFIED trên PostgreSQL thật (project Compose cô lập `agriguard-test`), gồm dữ liệu còn sau khi restart container.

## ADR-007 — SQLAlchemy Async

- **Status:** ACCEPTED
- **Context:** `configs/database.py` dùng `AsyncEngine`, `async_sessionmaker`, `DeclarativeBase`. `uv.lock` resolve SQLAlchemy **2.1.10** trong khi code cũ viết theo quy ước 2.0 (AUD-043).
- **Decision:** SQLAlchemy 2.x async với typed mappings (`Mapped[...]`, `mapped_column`). Giữ version đã khóa.
- **Rationale:** Đồng bộ với FastAPI async; typed mappings tương thích mypy strict.
- **Alternatives:** SQLAlchemy sync, SQLModel, raw asyncpg.
- **Consequences:** Không gọi I/O đồng bộ trong event loop.
- **Validation:** BE-03 — VERIFIED: engine/session/health check/transaction chạy đúng với 2.1.10; giữ version đã khóa.

## ADR-008 — asyncpg

- **Status:** ACCEPTED
- **Context:** asyncpg 0.32.0 đã khóa; không có `py.typed` nên mypy báo `import-untyped` (AUD-040).
- **Decision:** asyncpg là PostgreSQL driver.
- **Rationale:** Driver async phổ biến nhất cho SQLAlchemy async.
- **Alternatives:** psycopg 3 async.
- **Consequences:** Kiểu dữ liệu asyncpg chưa có stubs.
- **Validation:** BE-03 — VERIFIED. Code không import `asyncpg` trực tiếp (lỗi được phân loại qua SQLSTATE), nên **không** thêm `asyncpg-stubs`.

## ADR-009 — Alembic

- **Status:** ACCEPTED
- **Context:** AUD-002 đã được xử lý tại BE-03: `alembic/env.py` lấy `metadata` từ `src/db/models/__init__.py` (Declarative Base tại `src/db/base.py`) và URL từ settings; có revision `baseline` rỗng.
- **Decision:** Alembic là công cụ migration duy nhất. Schema chỉ thay đổi qua migration.
- **Rationale:** Version hóa schema, review được.
- **Alternatives:** `Base.metadata.create_all()` — cấm dùng cho application startup.
- **Consequences:** Không tự động chạy migration khi import module hoặc khi application khởi động; migration là bước tường minh.
- **Validation:** BE-03 — VERIFIED: `upgrade head` online/offline (`--sql`), `downgrade base`, `alembic check` trên DB test cô lập. Đăng ký model nghiệp vụ: BE-05.

## ADR-010 — Explicit transaction management

- **Status:** ACCEPTED
- **Context:** AUD-011 đã được xử lý tại BE-03: `Database.session()` và dependency `get_db_session` không commit, rollback khi lỗi.
- **Decision:** Database dependency chỉ cung cấp session và đảm bảo đóng/rollback; **không tự commit**. Transaction thuộc về service/use case.
- **Rationale:** Commit rõ ràng, lỗi commit không bị che sau khi response đã gửi.
- **Alternatives:** Commit-per-request trong dependency (hiện trạng) — bị loại.
- **Consequences:** Repository không commit (có thể `flush`). Service mở transaction tường minh; rollback khi lỗi.
- **Validation:** BE-03 — VERIFIED trên PostgreSQL thật: `async with session.begin()` commit; lỗi → rollback; session/dependency không tự commit.

## ADR-011 — Pydantic Settings v2

- **Status:** ACCEPTED
- **Context:** `configs/settings.py` dùng pydantic-settings v2 nhưng chứa ~190 fields của dự án cũ và khởi tạo settings tại import time (AUD-005, AUD-008).
- **Decision:** Mọi cấu hình đi qua Pydantic Settings v2; validate trước khi application dùng.
- **Rationale:** Typed, fail-fast, `SecretStr` cho secrets.
- **Alternatives:** `os.getenv` rải rác — cấm.
- **Consequences:** Không gọi `os.getenv` trong business code; settings được truy cập qua một accessor duy nhất.
- **Validation:** BE-03 — VERIFIED: settings viết lại cho AgriGuard AI, không đọc env tại import time, `get_settings()` cache.

## ADR-012 — Demo Authentication

- **Status:** ACCEPTED
- **Context:** PO xác nhận chưa cần authentication chuẩn; frontend hiện dùng mock login.
- **Decision:** Demo Authentication: tài khoản demo cấu hình qua environment, opaque token ngẫu nhiên (`secrets`), session trong bộ nhớ có expiration, logout vô hiệu hóa session. Provisional endpoints: `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout`.
- **Rationale:** Đủ cho demo, không cần bảng users/sessions, không cần dịch vụ ngoài.
- **Alternatives:** JWT, Refresh Token, OAuth, Keycloak — không dùng trong giai đoạn demo.
- **Consequences:** Không registration, không password reset, không email verification; không bảng users/roles/permissions/sessions. Chỉ bật khi được cấu hình tường minh cho môi trường demo. Danh sách tài khoản/role lấy từ frontend audit (sơ bộ tại BE-03, chốt tại BE-05), không tự đặt.
- **Validation:** BE-05 (contract tài khoản/role từ frontend), BE-06 (triển khai, test login/me/logout/expiry). **BE-06 — VERIFIED:** `src/modules/auth/` (`DemoAuthService`, `SessionStore`, `LoginRateLimiter`); mật khẩu `SecretStr` chỉ từ environment, bắt buộc khi bật, không placeholder, ≥ 8 ký tự (≥ 12 khi `APP_ENV=demo`), khác nhau; so sánh SHA-256 digest bằng `hmac.compare_digest` (identifier lạ cũng so với digest giả); cùng `401 INVALID_CREDENTIALS` cho mọi sai sót; `429` sau `DEMO_AUTH_LOGIN_MAX_FAILURES` lần sai; `APP_ENV=production` + bật → từ chối khởi động, service tự tắt ở production; log không chứa mật khẩu/token/`Authorization` (kiểm chứng trên log uvicorn thật). Không `refreshToken` (frontend ADAPT, FD-15). Ghi nhận BE-03: frontend kỳ vọng `refreshToken`, quên/đặt lại/đổi mật khẩu và quản lý user — vượt phạm vi ADR này, cần PO quyết định tại BE-05.
- **Định hướng PO (D03, BE-03.1 — DEFERRED tới BE-05/BE-06, chưa triển khai):** tài khoản demo cấu hình sẵn (qua environment); access token opaque lưu trong bộ nhớ; **không** JWT, **không** refresh token; **không** quên/đặt lại/đổi mật khẩu; **chưa** có CRUD user; 3 role `ADMIN`, `FARMER`, `TECHNICIAN` (ADR-014); kiểm tra quyền ở backend; upload ảnh bằng `multipart/form-data`; ảnh lưu thật trong MinIO (ADR-015); bổ sung detection mode mới cho inference thật (ADR-016/017, BE-04/BE-07). Frontend contract chi tiết (bao gồm cách frontend xử lý việc không có `refreshToken`) chốt tại BE-05.

## ADR-013 — Production password hashing deferred

- **Status:** DEFERRED
- **Context:** Demo credentials được cấp qua environment; không có bảng users.
- **Decision:** Hoãn thiết kế password hashing chuẩn production. Trong demo, so sánh credential bằng hàm constant-time (`secrets.compare_digest`).
- **Rationale:** Tránh thêm dependency và schema chưa cần.
- **Alternatives:** Argon2/bcrypt ngay từ đầu.
- **Consequences:** Không được dùng credentials thật; không đưa demo auth vào production thật.
- **Validation:** Quyết định lại khi chuyển sang authentication chuẩn.

## ADR-014 — Simple Role-based Authorization

- **Status:** ACCEPTED (BE-06)
- **Context:** Danh sách role và quyền chưa được xác định; phải lấy từ frontend.
- **Decision (đề xuất):** Mỗi user có một role; kiểm tra role và phạm vi dữ liệu ở backend qua dependency dùng chung. Frontend ẩn nút **không** phải là authorization.
- **Rationale:** Đơn giản, đủ cho demo.
- **Alternatives:** Permission matrix chi tiết, ABAC — over-engineering.
- **Consequences:** Mọi API thay đổi dữ liệu phải kiểm tra role và phạm vi ở backend.
- **Validation:** BE-05 chốt ma trận quyền tối thiểu (frontend có 3 role ADMIN/FARMER/TECHNICIAN và 16 permission — ghi nhận sơ bộ tại BE-03). D03 (BE-03.1): PO định hướng đúng 3 role `ADMIN`, `FARMER`, `TECHNICIAN`, kiểm tra quyền ở backend. BE-05: ma trận role → permission đề xuất từ frontend `DEFAULT_ROLES` ([API_SPECIFICATION.md §3](../api/API_SPECIFICATION.md)), không phân quyền theo phạm vi vườn trong demo (OD-02); ADR vẫn PROPOSED tới khi PO duyệt ma trận và BE-06 triển khai. **BE-06 — ACCEPTED/VERIFIED:** PO mô tả vai trò trong prompt BE-06; ma trận tĩnh `src/modules/auth/accounts.py` (14 permission; không có `users:manage`, `demo:reset`), FARMER không `farm:write`/`station:sync`, TECHNICIAN không `settings:*` ([API_SPECIFICATION.md §3](../api/API_SPECIFICATION.md)); `src.core.security.require_permission` trên mọi endpoint ghi; GET chỉ cần đăng nhập. OD-16 (đề xuất): PO xác nhận quyền cài đặt của TECHNICIAN trước BE-08.

## ADR-015 — MinIO

- **Status:** ACCEPTED (PO quyết định tại BE-03; kiểm chứng thực tế tại BE-03)
- **Context:** Cần lưu ảnh bẫy, ảnh kết quả detection và báo cáo. PO phê duyệt dependency `minio` (SDK chính thức) tại BE-03.
- **Decision:** Object storage MinIO (S3 API) qua adapter `src/infrastructure/storage/`; 3 bucket private (`agriguard-originals`, `agriguard-detections`, `agriguard-reports`); database chỉ lưu metadata và object key; trình duyệt đọc ảnh qua **presigned GET URL ngắn hạn** được ký cho `MINIO_PUBLIC_ENDPOINT`.
- **Rationale:** Không lưu binary trong PostgreSQL; S3-compatible nên thay thế được.
- **Alternatives:** Local filesystem volume; backend proxy stream ảnh (vẫn có thể dùng `stream_object` khi cần); lưu binary trong PostgreSQL (loại).
- **Consequences:** Bootstrap một lần (`python -m src.infrastructure.storage.bootstrap`) dùng root credentials để tạo bucket, policy giới hạn và app user; ứng dụng chỉ dùng app user (không tạo/xóa bucket). Môi trường public cần endpoint MinIO HTTPS cho presigned URL (chưa triển khai — BE-10). SDK kéo theo `argon2-cffi`, `argon2-cffi-bindings`, `pycryptodome` (transitive, dùng cho admin API) — được PO chấp thuận tại BE-03.1 (D01), không dùng cho authentication. Bootstrap là **non-destructive** (BE-03.1, AUD-054): bucket chưa có → tạo private; bucket private có sẵn → giữ nguyên; bucket có sẵn với policy cấp quyền (`Allow`) → từ chối trước mọi thay đổi và yêu cầu admin xử lý tường minh; không bao giờ xóa/ghi đè bucket policy, object hay bucket; chỉ tạo/cập nhật policy do nó quản lý (`APP_POLICY_NAME` (`src/infrastructure/storage/bootstrap.py`, dạng `<app-user>-readwrite`)); app user có sẵn giữ nguyên secret. Adapter giới hạn số blocking SDK call đồng thời đúng bằng `MINIO_MAX_CONCURRENCY` (thread pool riêng + semaphore nhả khi thread kết thúc, AUD-055); cancellation/timeout **không** dừng một SDK call đang chạy — call đó vẫn giữ slot tới khi kết thúc (giới hạn bởi urllib3 timeout).
- **Validation:** BE-03 — VERIFIED trên MinIO thật: CRUD, stream, multipart, presigned URL (truy cập thật, hết hạn, giả mạo chữ ký), anonymous bị từ chối, app user không quản lý bucket, bootstrap idempotent, dữ liệu còn sau restart. BE-03.1 — VERIFIED trên MinIO thật: bootstrap lần đầu/lần hai, bucket private có sẵn, bucket có policy không phù hợp bị từ chối và policy/object giữ nguyên, root credentials sai, app user có sẵn với secret khác không bị ghi đè, bootstrap đồng thời; số `put_object` đồng thời ≤ giới hạn; stream dừng sớm trả connection. BE-05 (thiết kế): database lưu bucket + object key + metadata (không binary, không URL); object key `<category>/<yyyy>/<mm>/<uuid>.<ext>`; contract truy cập ảnh = URL tuyệt đối ngắn hạn, mặc định presigned, backend proxy là phương án thay thế (OD-10); không lifecycle/retention tự động trong demo; compensation khi lỗi ghi trong [DETECTION_WORKFLOW.md](../api/DETECTION_WORKFLOW.md). BE-07 (OD-10, D03) — VERIFIED trên MinIO thật: trình duyệt đọc ảnh qua `GET /api/v1/images/{token}` (token HMAC-SHA256 do backend ký bằng `IMAGE_URL_SECRET`, hết hạn sau `IMAGE_URL_TTL_SECONDS`, phạm vi theo bucket + tiền tố key); presigned URL **không** dùng cho trình duyệt; MinIO không được expose; token sai/giả/hết hạn → 403; object thiếu → 404; path chứa token được che trong log.

## ADR-016 — Ultralytics YOLO

- **Status:** ACCEPTED (BE-04: PO phê duyệt `torch`, `ultralytics`, `pillow`, `torchvision` trong task BE-04; triển khai và kiểm chứng chức năng)
- **Context:** Checkpoint `models/yolo/v3/best.pt` (SHA-256 `eb51ae3a…bd2f59c`, PyTorch zip chứa pickle) do PO cung cấp. BE-04 xác định: kiến trúc `yolo26n` (Ultralytics YOLO26, thư mục `v3` là phiên bản model của dự án), task `detect`, class `0: ray_chong_canh`, train bằng Ultralytics 8.4.182.
- **Decision:** Dùng Ultralytics `==8.4.182` (đúng phiên bản train) để load checkpoint và chạy object detection trên CPU; PyTorch CPU từ index chính thức `download.pytorch.org/whl/cpu`. Load bằng chế độ restricted `weights_only=True` (`ULTRALYTICS_SAFE_LOAD`), offline, không auto-install; chỉ khi SHA-256 khớp. Chi tiết: [docs/ai/INFERENCE_ENGINE.md](../ai/INFERENCE_ENGINE.md).
- **Rationale:** Checkpoint có dạng của Ultralytics training output (`best.pt`).
- **Alternatives:** Export ONNX và chạy bằng ONNX Runtime — ngoài phạm vi theo quyết định PO tại BE-04 (không export/quantize/tối ưu).
- **Consequences:** Phụ thuộc PyTorch (image lớn hơn). Ultralytics kéo theo transitive `ultralytics-platform` → `httpx2` (mâu thuẫn AUD-039, chờ PO quyết định). Ultralytics khi import thay `PIL.Image.open`/`torch.save` toàn process và đặt `OMP_NUM_THREADS=1` — engine không dựa vào `Image.open`. **Cần PO xác nhận license của Ultralytics (AGPL-3.0 hoặc license thương mại) cho mục đích sử dụng của dự án** — chưa được xác nhận.
- **Validation:** BE-04 — VERIFIED: phân tích tĩnh pickle (chỉ `torch.*`, `ultralytics.*`, `collections.OrderedDict`, `builtins.set`); load restricted trong sandbox không network; task/class mapping/kiến trúc; inference CPU thật trên 10 ảnh local (10/10 thành công), output schema hợp lệ. Theo quyết định PO: **không** đánh giá accuracy, **không** benchmark (model đã được validate/test trong giai đoạn training).

## ADR-017 — In-process inference service

- **Status:** ACCEPTED (BE-08, quyết định PO D01)
- **Context:** Không Redis, không Celery (ADR-018, ADR-019); demo chạy một worker (ADR-028).
- **Decision:** Inference chạy trong process backend: model load một lần trong application lifespan; inference blocking chạy ngoài event loop (thread) với giới hạn đồng thời.
- **Rationale:** Đơn giản nhất, không cần hàng đợi.
- **Alternatives:** Worker process riêng, inference server riêng.
- **Consequences:** Latency/memory của inference ảnh hưởng trực tiếp đến API process; cần concurrency limit và timeout.
- **Validation:** BE-04 — engine-level VERIFIED (MOCKED + REAL): model load một lần; một worker thread riêng nên model không chạy song song; hàng đợi giới hạn `AI_MAX_PENDING_REQUESTS` (fail-fast `INFERENCE_BUSY`); timeout tổng `AI_INFERENCE_TIMEOUT_SECONDS`; inference đang chạy không bị ngắt và giữ slot tới khi xong; shutdown hủy việc đang chờ. Theo quyết định PO tại BE-04: không benchmark latency/memory. Tích hợp vào application lifespan và Detection Service: BE-07 (quyết định cuối cùng sau tích hợp). **BE-07 — tích hợp VERIFIED (REAL):** engine tạo và nạp một lần trong lifespan khi `AI_ENABLED=true`, đóng trước khi tắt app; readiness có check `ai`; analyze qua HTTP thật (uvicorn) và trong container Docker; timeout/lỗi inference trả 503/500 và dọn object (fault injection trên PostgreSQL + MinIO thật). Status giữ PROPOSED chờ PO. **BE-08 — ACCEPTED (PO D01):** không tách microservice, không hàng đợi; luồng nghiệp vụ đầy đủ (analyze → xác nhận → cảnh báo → báo cáo) với model thật qua uvicorn (`tests/e2e/test_business_http_real.py`) và trong container Docker (`tests/e2e/test_docker_stack.py`) — VERIFIED. Không benchmark latency/memory (quyết định PO BE-04).

## ADR-018 — Không Redis

- **Status:** ACCEPTED
- **Context:** `configs/settings.py` hiện còn bắt buộc `REDIS_PASSWORD` khi production (AUD-007) — tàn dư dự án cũ, đã loại bỏ ở BE-03.
- **Decision:** Không dùng Redis.
- **Rationale:** Không có nhu cầu cache/queue/session phân tán trong demo.
- **Alternatives:** Redis cho session/cache.
- **Consequences:** Session demo nằm trong bộ nhớ (ADR-028); không scale ngang.
- **Validation:** BE-03 — VERIFIED: không có dependency hoặc setting Redis.

## ADR-019 — Không Celery

- **Status:** ACCEPTED
- **Context:** Inference in-process (ADR-017).
- **Decision:** Không dùng Celery hay task queue phân tán.
- **Rationale:** Giảm hạ tầng cho demo.
- **Alternatives:** Celery/RQ/Dramatiq.
- **Consequences:** Tác vụ dài phải có giới hạn và timeout trong process.
- **Validation:** Không có dependency Celery.

## ADR-020 — Loguru, colored console logging

- **Status:** ACCEPTED
- **Context:** BE-03 viết lại `configs/logging_settings.py`: một sink stdout, logger Uvicorn/SQLAlchemy/Alembic chuyển sang Loguru, access log riêng có request ID (AUD-024 đã xử lý).
- **Decision:** Loguru; console có màu ở development, console không màu phù hợp Docker ở môi trường triển khai; log level cấu hình được.
- **Rationale:** Đơn giản, đọc dễ, một sink stdout/stderr.
- **Alternatives:** stdlib logging + structlog.
- **Consequences:** Không file handler mặc định; không log secrets, mật khẩu, Authorization header, token, toàn bộ request body.
- **Validation:** BE-03 — VERIFIED: không log trùng, không lộ secrets trong log host/container, `LOG_JSON=true` cho JSON lines.

## ADR-021 — Ruff

- **Status:** ACCEPTED
- **Context:** Cấu hình tại `[tool.ruff]` (BE-01): py312, line-length 100, rules E/F/W/I/UP/B/SIM/ASYNC.
- **Decision:** Ruff cho lint và format.
- **Rationale:** Nhanh, một công cụ.
- **Alternatives:** flake8 + black + isort.
- **Consequences:** File mới phải pass `ruff check` và `ruff format --check`. File cũ được format khi được remediation (AUD-042).
- **Validation:** BE-03 — VERIFIED: `ruff check` và `ruff format --check` 0 findings toàn repository.

## ADR-022 — Mypy strict

- **Status:** ACCEPTED
- **Context:** `[tool.mypy] strict = true`, `files = ["configs", "alembic/env.py"]`; baseline 12 lỗi (BE-01).
- **Decision:** Mypy strict cho toàn bộ source.
- **Rationale:** Bắt lỗi sớm, nhất là với code copy từ dự án cũ.
- **Alternatives:** Không type-check, hoặc pyright.
- **Consequences:** `files` đã mở rộng tại BE-03: `configs`, `src`, `tests`, `alembic/env.py`, `alembic/versions`. Không blanket ignore.
- **Validation:** BE-03 — VERIFIED: 0 lỗi, 0 `type: ignore`.

## ADR-023 — Pytest

- **Status:** ACCEPTED
- **Context:** pytest 9.2, pytest-asyncio 1.5, pytest-cov 7.1 đã cài; `pytest.ini` còn markers/paths của dự án cũ (AUD-025).
- **Decision:** Pytest với ba lớp test: unit, integration, e2e.
- **Rationale:** Chuẩn phổ biến, hỗ trợ async.
- **Alternatives:** unittest.
- **Consequences:** Integration test dùng PostgreSQL thật trong môi trường test cô lập; report phân biệt MOCKED / REAL / NOT_EXECUTED.
- **Validation:** BE-03 — VERIFIED: markers phân tách UNIT / MOCKED / REAL PostgreSQL / REAL MinIO / REAL HTTP / Docker.

## ADR-024 — API prefix `/api/v1`

- **Status:** ACCEPTED
- **Context:** Frontend chưa được audit; base URL mà mock services dự kiến chưa xác minh.
- **Decision:** Mọi REST endpoint dưới `/api/v1`.
- **Rationale:** Versioning đơn giản.
- **Alternatives:** Không prefix; version qua header.
- **Consequences:** Health/readiness nằm ngoài prefix: `/health/live`, `/health/ready` (BE-03).
- **Validation:** BE-03 — VERIFIED: frontend mặc định `http://localhost:8000/api/v1`; đối chiếu chi tiết từng endpoint tại BE-05.

## ADR-025 — Docker Compose

- **Status:** ACCEPTED (BE-03.1, D04). Lý do: thiết kế Compose do PO yêu cầu tường minh trong BE-03; đã triển khai và kiểm chứng runtime ở BE-03 và kiểm chứng lại ở BE-03.1; không có bằng chứng mâu thuẫn. Hạng mục HTTPS/public deployment là validation của BE-10, không thay đổi quyết định.
- **Context:** BE-03 tạo `Dockerfile`, `compose.yaml`, `.dockerignore`; `docker/backend-entrypoint.sh` không còn tự chạy migration (AUD-015, AUD-016 đã xử lý).
- **Decision:** Compose gồm 3 service chạy lâu dài (backend một worker, PostgreSQL, MinIO) + job một lần `storage-bootstrap` (profile `bootstrap`); volume `postgres_data`, `minio_data`; port chỉ bind `127.0.0.1`.
- **Rationale:** Tái lập môi trường demo bằng vài lệnh tường minh.
- **Alternatives:** Chạy trực tiếp trên host (vẫn hỗ trợ: infra trong Docker, backend qua `uv run`); Kubernetes (over-engineering).
- **Consequences:** Migration và bootstrap là bước tường minh. HTTPS cho backend/MinIO public chưa có (BE-10).
- **Validation:** BE-03 — VERIFIED: `docker compose config`, build image non-root, backend healthy, ready 200, persistence sau restart (project `agriguard-test`) và stack mặc định `agriguard`. BE-03.1 — VERIFIED lại: `docker_integration` (bootstrap container, backend hardened non-root/không `.env`/port `127.0.0.1`, readiness không lộ tên bucket, persistence PostgreSQL/MinIO). Test stack dùng compose project riêng `agriguard-test` + `.env.test` (AUD-057). Còn lại: HTTPS và deployment public (BE-10).

## ADR-026 — UTC datetime storage

- **Status:** ACCEPTED
- **Context:** Cần thống nhất thời gian giữa backend, database và frontend.
- **Decision:** Lưu thời gian dạng timezone-aware UTC (`timestamptz`); tạo thời gian bằng `datetime.now(UTC)`.
- **Rationale:** Tránh lỗi múi giờ.
- **Alternatives:** Lưu giờ địa phương.
- **Consequences:** Không dùng `datetime.utcnow()` hay datetime naive.
- **Validation:** BE-03 — VERIFIED (timestamptz round-trip UTC, server timezone UTC); BE-05 (schema).

## ADR-027 — Asia/Ho_Chi_Minh display timezone

- **Status:** ACCEPTED
- **Context:** `configs/settings.py` hiện mặc định `Asia/Bangkok` (AUD-033).
- **Decision:** Múi giờ hiển thị và tính toán theo ngày (báo cáo, thống kê theo ngày) là `Asia/Ho_Chi_Minh`.
- **Rationale:** Người dùng tại Việt Nam.
- **Alternatives:** Để frontend tự chuyển đổi hoàn toàn.
- **Consequences:** API trả ISO 8601 có offset; ranh giới "ngày" trong báo cáo dùng Asia/Ho_Chi_Minh.
- **Validation:** BE-03 — VERIFIED (`TIMEZONE`, `serverTime` +07:00); BE-05 (frontend hiển thị).

## ADR-028 — In-memory demo session

- **Status:** ACCEPTED
- **Context:** Không Redis, không bảng sessions.
- **Decision:** Session demo lưu trong bộ nhớ process; có TTL, giới hạn số session, loại bỏ session hết hạn; chạy **một** application worker.
- **Rationale:** Đơn giản nhất cho demo.
- **Alternatives:** Session trong PostgreSQL; Redis.
- **Consequences:** Restart backend làm mất mọi session; không chạy nhiều worker/replica.
- **Validation:** Test expiry, giới hạn số session, logout. **BE-06 — VERIFIED:** token `secrets.token_urlsafe(32)`, store chỉ giữ SHA-256; TTL tuyệt đối (24 giờ / 7 ngày khi `remember`); giới hạn `DEMO_AUTH_MAX_SESSIONS` (bỏ session hết hạn trước, rồi cũ nhất); logout; test uvicorn thật xác nhận restart làm mất session. Docker/compose chạy `--workers 1`.

## ADR-029 — Replaceable authentication module

- **Status:** ACCEPTED
- **Context:** Demo Authentication sẽ được thay bằng authentication chuẩn sau này.
- **Decision:** Business modules chỉ phụ thuộc vào `CurrentUser` và dependency kiểm tra role dùng chung; không phụ thuộc cơ chế lưu token hay session store.
- **Rationale:** Thay cơ chế auth mà không viết lại nghiệp vụ.
- **Alternatives:** Mỗi module tự đọc token.
- **Consequences:** Cơ chế lưu token chỉ nằm trong module auth.
- **Validation:** Kiểm tra import: không module nghiệp vụ nào import session store. **BE-06 — VERIFIED:** `src/core/security.py` định nghĩa `CurrentUser`, `Permission`, `Authenticator` (Protocol) và dependency; `DemoAuthService` được gắn vào `app.state.authenticator` trong `create_app`. `src/modules/{farms,plots,stations}` không import `src.modules.auth` (đồng hồ dùng chung ở `src/utils/clock.py`).

## ADR-030 — API response conventions

- **Status:** ACCEPTED (PO quyết định tại BE-03.1, D02 / AUD-047)
- **Context:** Frontend (`bc15102_fe`) dùng nguyên response body; audit BE-03 phát hiện chuẩn response cũ (wrapper `success/data`) mâu thuẫn với frontend.
- **Decision:** (1) Success response trả **raw** typed schema, không wrapper. (2) Danh sách trả **raw JSON array**. (3) JSON field **camelCase** (`src.core.schemas.ApiSchema`). (4) Enum value **UPPER_CASE**. (5) DELETE thành công trả **204 No Content** không body. (6) Lỗi trả error envelope `{"success": false, "detail", "errors"?, "error": {"code", "message", "details", "request_id"}, "meta": {"request_id", "timestamp"}}` + header `X-Request-ID`; `detail` (string) và `errors` (map field → message, chỉ có khi lỗi theo field) là các trường frontend đọc.
- **Rationale:** Khớp frontend hiện tại, tránh lớp chuyển đổi.
- **Alternatives:** Wrapper `{success, data, meta}` cho success — loại vì frontend không dùng.
- **Consequences:** Pagination chưa áp dụng (frontend phân trang phía client); nếu cần, chốt tại BE-05 mà không phá vỡ quy ước raw array. Chi tiết: [RESPONSE_STANDARD.md](../api/RESPONSE_STANDARD.md).
- **Validation:** BE-03.1 — VERIFIED với implementation hiện tại (`configs/responses.py`, `src/core/schemas.py`, health/info routes; test mocked + real HTTP: error envelope, 404/405/422/500, camelCase). Enum, list và 204 chưa có endpoint áp dụng. BE-05: contract business endpoints thiết kế theo ADR này ([API_SPECIFICATION.md](../api/API_SPECIFICATION.md)); không thêm pagination (frontend lọc phía client); id xuất dạng chuỗi số. Kiểm chứng runtime tại BE-06+.
