# AGENTS.md — Quy tắc bắt buộc cho coding agents

Tài liệu này là **quy tắc bắt buộc** cho mọi coding agent (và developer) làm việc trong repository `bc15102_be`. Đọc toàn bộ trước khi làm bất kỳ task nào.

Tài liệu chi tiết:

- [docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md) — kiến trúc hiện tại và mục tiêu
- [docs/architecture/ADR.md](docs/architecture/ADR.md) — các quyết định kiến trúc và trạng thái
- [docs/architecture/PROJECT_STRUCTURE.md](docs/architecture/PROJECT_STRUCTURE.md) — cấu trúc, đặt tên, import
- [docs/architecture/DEVELOPMENT_ROADMAP.md](docs/architecture/DEVELOPMENT_ROADMAP.md) — lộ trình và trạng thái task

Nếu AGENTS.md mâu thuẫn với tài liệu khác, **dừng lại và báo cáo** cho Project Owner (PO); không tự chọn.

---

## 1. Project overview

- **AgriGuard AI**: giám sát rầy chổng cánh trên cây có múi qua trạm bẫy dính thông minh, camera và AI object detection (YOLO).
- Backend: repository này (`bc15102_be`), Python/FastAPI.
- Frontend: `bc15102_fe` (React + Vite) trên Cloudflare, hiện dùng mock services. Backend thay mock services bằng REST API thật.
- Model checkpoint: `models/yolo/v3/best.pt` (do PO cung cấp, **chưa** được kiểm chứng).
- Mục tiêu: **bản demo hoạt động thực tế**, không phải hệ thống enterprise. Ưu tiên: correctness → simplicity → frontend compatibility → maintainability → reproducibility → security phù hợp demo. Không over-engineering.

## 2. Current development scope

- Roadmap mới BE-00 → BE-10 (xem DEVELOPMENT_ROADMAP.md, có bảng ánh xạ từ roadmap cũ). BE-03, BE-03.1, BE-04 hoàn thành (BE-04 ACCEPTED, quyết định PO D01–D04 trong ADR.md). BE-05 hoàn thành (ACCEPTED; quyết định PO OD-01..OD-15 ban hành cùng prompt BE-06). BE-06 hoàn thành (ACCEPTED qua prompt BE-07). BE-07 hoàn thành (ACCEPTED qua prompt BE-08). BE-08 (Business Modules, quyết định PO D01–D09 trong ADR.md) đã triển khai; chờ PO review. Không bắt đầu BE-09 khi PO chưa yêu cầu.
- Sau BE-03 backend **khởi động được** (`src.main:app`) và kết nối PostgreSQL + MinIO thật; AUD-001, AUD-002, AUD-004 đã xử lý. `configs/`, `alembic/`, `docker/`, `pytest.ini` đã được viết lại; vẫn kiểm tra lại khi sửa.
- Chỉ Authentication được đơn giản hóa (Demo Authentication); hạ tầng và nghiệp vụ còn lại phải triển khai thực tế, không mock trong runtime.
- BE-05 có business schema (ORM + migration) và contract API (`docs/api/`). BE-06 triển khai Demo Authentication, users/roles (chỉ đọc), vùng/vườn/lô/trạm/cấu hình/phiên bẫy và lệnh seed tường minh `scripts/seed_demo.py` theo [docs/api/API_SPECIFICATION.md](docs/api/API_SPECIFICATION.md). BE-07 triển khai AI detection (upload multipart/ảnh mẫu → inference thật → nháp → xác minh/hiệu chỉnh/loại bỏ/bỏ nháp), proxy ảnh token ký ngắn hạn, monitoring tính từ kết quả `VERIFIED`/`ADJUSTED`, hoạt động, lệnh nhập ảnh mẫu `scripts/import_sample_images.py`. BE-08 triển khai alert engine (trong transaction xác nhận detection; một cảnh báo mở mỗi trạm, nâng mức tại chỗ, không tự đóng, ảnh đến muộn không phát sinh cảnh báo), quản lý cảnh báo, nhật ký (thay tấm bẫy dùng lifecycle phiên bẫy), bảo trì, ảnh đính kèm (MinIO private), báo cáo (CSV UTF-8 lưu bucket `reports`, tải có xác thực), cài đặt/ngưỡng, thông báo theo tài khoản, `latestRecord`/`latestImage`; không migration, không dependency mới. Tích hợp frontend (BE-09): [docs/api/FRONTEND_INTEGRATION_CHECKLIST.md](docs/api/FRONTEND_INTEGRATION_CHECKLIST.md).

## 3. Architecture decisions

Tóm tắt (chi tiết và trạng thái trong ADR.md). Không tự thay đổi ADR.

| Nhóm | Quyết định |
|---|---|
| Runtime | Python 3.12; uv là package manager duy nhất; một `.venv` duy nhất |
| Web | FastAPI; modular monolith; prefix `/api/v1` |
| Data | PostgreSQL; SQLAlchemy 2.x async; asyncpg; Alembic; explicit transactions; lưu thời gian UTC; hiển thị Asia/Ho_Chi_Minh |
| Config | Pydantic Settings v2 |
| Auth | Demo Authentication (opaque token, in-memory session, một worker); thay thế được; password hashing production: DEFERRED; role-based authorization: PROPOSED |
| Storage / AI | MinIO qua adapter: ACCEPTED (BE-03); ảnh cho trình duyệt qua proxy backend token ký ngắn hạn (OD-10/D03, BE-07); Ultralytics YOLO: ACCEPTED (BE-04); inference in-process: ACCEPTED (BE-08, PO D01 — không microservice, không Redis/Celery) |
| Không dùng | Redis, Celery, JWT/Refresh Token/OAuth/Keycloak (trong giai đoạn demo) |
| Tooling | Loguru; Ruff; Mypy strict; Pytest; Docker Compose (ACCEPTED tại BE-03.1 — ADR-025) |
| Response | Raw success body, raw JSON array, camelCase, enum UPPER_CASE, DELETE 204, error envelope có `detail`/`errors` (ACCEPTED tại BE-03.1 — ADR-030) |

ADR ở trạng thái PROPOSED chỉ được triển khai sau task kiểm chứng tương ứng. Nếu phát hiện một ADR không khả thi: ghi blocker, đề xuất phương án, chờ PO.

## 4. Repository structure

```
configs/          settings, database (Database), responses, exceptions, logging (giữ nguyên vị trí)
alembic/          migration environment + versions/ (baseline rỗng + business schema 409f024fc5ef
                  + corrective 7c3e91d2a4b6 — OD-09/OD-12, BE-06
                  + 951482655c72 — quan sát lịch sử DEMO, BE-10A.1)
src/
  main.py         create_app() + lazy `app` (uvicorn src.main:app)
  api/            router.py, routes/ (health, info)
  core/           lifespan, dependencies, middleware/request_id, schemas (ApiSchema),
                  security (CurrentUser, Permission, require_permission), ids
  db/             base.py (Base), errors.py, models/ (20 bảng: enums, common, farms, stations,
                  detections, alerts, journals, operations)
  infrastructure/ storage/ (MinIO adapter, bootstrap), inference/ (engine BE-04)
  modules/        common.py, auth/, users/, farms/, plots/, stations/ (BE-06),
                  detections/, monitoring/, images/ (BE-07), settings/, notifications/,
                  attachments/, alerts/, journals/, maintenance/, reports/ (BE-08)
  utils/          clock.py, text.py
scripts/          seed_demo.py (BE-06), import_sample_images.py (BE-07), model_validation/ (BE-04)
backups/          dump database local (git-ignored, quyền 700/600 — D10; không commit, không đọc nội dung vào báo cáo)
models/yolo/v3/   best.pt (git-ignored tạm thời — không sửa, không di chuyển)
docs/architecture/ (+ DATABASE_DESIGN, DATA_DICTIONARY), docs/api/ (RESPONSE_STANDARD,
                  API_SPECIFICATION, FRONTEND_BACKEND_MAPPING, DETECTION_WORKFLOW,
                  FRONTEND_INTEGRATION_CHECKLIST), docs/ai/
docker/backend-entrypoint.sh, Dockerfile, compose.yaml, .dockerignore, .env.example
tests/            unit/, integration/, e2e/, fixtures/, support.py
```

Chi tiết, trạng thái EXISTING/CREATED/PLANNED/DEFERRED: PROJECT_STRUCTURE.md.

## 5. Package management rules

- Chỉ dùng **uv**: `uv add`, `uv remove`, `uv lock`, `uv sync --locked`, `uv run`.
- **Không** `pip install`, không tạo `requirements*.txt`, Poetry hay Pipenv config.
- **Không** tạo virtual environment thứ hai.
- Thêm/xóa/nâng cấp dependency **phải được PO phê duyệt** trong task tương ứng. Không `uv lock --upgrade` khi không được yêu cầu.
- Sau mọi thay đổi dependency: `uv lock --check`, `uv sync --locked --group dev --check`, `uv pip check` phải PASS; báo cáo constraint và version đã resolve.
- `minio` (SDK chính thức) đã được PO phê duyệt và cài ở BE-03. Transitive dependencies của nó (`argon2-cffi`, `argon2-cffi-bindings`, `pycryptodome`, `urllib3`, …) được PO chấp thuận tại BE-03.1 (D01) **chỉ** với vai trò dependency của MinIO SDK; **không** dùng chúng để mở rộng authentication hay password hashing (ADR-013 vẫn DEFERRED).
- AI dependencies được PO phê duyệt và cài tại BE-04: `ultralytics==8.4.182`, `torch` + `torchvision` (CPU, index `pytorch-cpu` explicit trong `pyproject.toml`), `pillow`. `httpx2` có mặt **chỉ** như transitive của `ultralytics` (`ultralytics-platform`) — PO chấp nhận như transitive (D01, review BE-04), không override; không dùng trực tiếp trong code ứng dụng.
- `python-multipart` được PO phê duyệt và cài tại BE-07 (D06/OD-13): `python-multipart>=0.0.37` (resolve 0.0.37), chỉ dùng cho form upload của FastAPI/Starlette.
- Dependencies chưa được phê duyệt (ví dụ onnxruntime, pyjwt, redis, celery, asyncpg-stubs) **không** được cài trước task tương ứng.

## 6. Python coding conventions

- Python 3.12; type annotations đầy đủ cho mọi function (mypy strict).
- Ruff: line length 100, double quotes, space indent, LF.
- Naming: package/module/function `snake_case`; class `PascalCase`; hằng số và settings field `UPPER_SNAKE_CASE`.
- Pydantic schemas: `<Entity>CreateRequest`, `<Entity>UpdateRequest`, `<Entity>DetailResponse`, `<Entity>ListItemResponse`, `<Entity>QueryParams`.
- Không side effect nặng tại import time: không kết nối DB/storage, không load model, không đọc file lớn.
- Datetime: luôn timezone-aware; tạo bằng `datetime.now(UTC)`; không dùng `datetime.utcnow()` hay datetime naive.
- Không để code chết, code comment-out, TODO không có task tham chiếu.
- File cũ chỉ được format khi được remediation trong task tương ứng (không format hàng loạt).

## 7. Layer responsibilities

Luồng: HTTP Request → Middleware → Router → Service → Repository hoặc Infrastructure → Database/Storage/AI Engine → Response.

| Layer | Được làm | Không được làm |
|---|---|---|
| Router | HTTP request/response, Pydantic validation, DI, auth/role check, status code, OpenAPI | Query DB, commit, load model, gọi storage SDK, business logic phức tạp |
| Service | Business logic, business validation, transaction boundary, điều phối repository/adapter, authorization theo phạm vi dữ liệu | Phụ thuộc FastAPI `Request`/`Response` khi không cần |
| Repository | SQLAlchemy queries, filter, sort, pagination, ORM mapping, `flush` khi cần | Business logic, commit |
| Infrastructure | Object storage, model loading, xử lý ảnh, inference, external adapters | HTTP endpoints |
| Schema | Pydantic v2 request/response | — |
| ORM | Mapping tại `src/db/models/` | Thay request schema; business workflow; HTTP logic |

Không trả ORM object trực tiếp ra API.

## 8. Import dependency rules

- Router → Service, Schemas, Dependencies, `src.core`.
- Service → Repository, Infrastructure adapters.
- Repository → ORM models, AsyncSession.
- Infrastructure → External SDK, Settings.
- ORM models → Declarative Base (`src.db.base.Base`).
- Infrastructure có thể import `configs.exceptions` (storage errors kế thừa `AppException`).
- `configs/` **không** import `src.*`.
- Module A chỉ gọi service công khai của module B; không import router hay repository của module khác.
- Không circular imports; không wildcard imports; không sửa `sys.path`; dùng absolute imports.
- Không tạo abstraction/generic repository "để dùng sau". Chỉ tạo interface khi cần cô lập external dependency để kiểm thử.

## 9. Configuration rules

- Mọi cấu hình qua Pydantic Settings v2; không `os.getenv` rải rác.
- Không hardcode credentials (database, storage, demo passwords) hay external URL trong business logic.
- Settings được validate trước khi application dùng; không kết nối dịch vụ ngoài hay load model tại import time.
- Secrets dùng `SecretStr`; không xuất hiện trong logs hay error responses.
- `.env` không bao giờ được commit; `.env.example` chỉ chứa placeholder an toàn.
- Nhóm settings (BE-03, `configs/settings.py`, mẫu `.env.example`): Application, Database, CORS, Logging, Demo Authentication, MinIO, Upload Limits, AI Inference, Image URLs (BE-07). `AI_ENABLED=true` (BE-07) nạp model trong lifespan; model không sẵn sàng → app vẫn chạy, readiness `ai: down`. `IMAGE_URL_SECRET` (SecretStr) bắt buộc khi `DEMO_AUTH_ENABLED=true`: ≥ 32 ký tự, không placeholder, khác mật khẩu DB/MinIO/demo; không hardcode, không log. `PUBLIC_BASE_URL` phải `https` khi `APP_ENV=production`. `DEMO_AUTH_ENABLED=true` (BE-06) yêu cầu `DEMO_{ADMIN,FARMER,TECHNICIAN}_PASSWORD` (SecretStr, không placeholder, ≥ 8 ký tự / ≥ 12 khi `APP_ENV=demo`, khác nhau) và bị từ chối khi `APP_ENV=production`. `DEMO_HISTORICAL_OBSERVATIONS_ENABLED` (BE-10A.1, mặc định `false`) cho phép thời điểm quan sát quá khứ do người dùng chọn và tự tạo phiên `DEMO_HISTORICAL` đã đóng (DETECTION_WORKFLOW §10); bị từ chối khi `APP_ENV=production`.
- Settings truy cập qua `get_settings()` (cache) hoặc `app.state.settings`; test truyền `Settings` vào `create_app(settings)`.
- MinIO root credentials (`MINIO_ROOT_*`) chỉ dùng cho container MinIO và job bootstrap; ứng dụng không đọc.

## 10. Database and transaction rules

- PostgreSQL + SQLAlchemy 2.x async + asyncpg; typed mappings (`Mapped`, `mapped_column`).
- Schema chỉ thay đổi qua **Alembic migration**. Không `create_all()` khi startup. Không tự chạy migration khi import module hay khi application khởi động.
- Database dependency **không tự commit**; chỉ cung cấp session và đảm bảo đóng/rollback.
- Transaction thuộc về service/use case; rollback phải được đảm bảo khi lỗi. Repository không commit.
- Thời gian lưu dạng UTC timezone-aware.
- Foreign keys bắt buộc cho quan hệ; unique constraint khi nghiệp vụ yêu cầu; index dựa trên query pattern thực tế.
- BE-05: PK `BIGINT GENERATED ALWAYS AS IDENTITY` (API xuất chuỗi số); enum non-native (VARCHAR + CHECK); không soft delete; FK mặc định RESTRICT (CASCADE/SET NULL chỉ theo DATABASE_DESIGN.md); actor là id demo account (VARCHAR, không FK). Chi tiết: [docs/architecture/DATABASE_DESIGN.md](docs/architecture/DATABASE_DESIGN.md).
- Development database ở head `951482655c72` (BE-10A.1, sau backup `backups/dev_before_be10a1.dump`; trước đó `7c3e91d2a4b6` từ BE-06, OD-14). Backup development database lưu trong `backups/` (git-ignored, quyền hạn chế); không in nội dung backup. Không viết lại migration đã apply (`409f024fc5ef`, `7c3e91d2a4b6`, `951482655c72`); thay đổi schema bằng revision mới. Không downgrade/reset development database. Không seed dữ liệu nghiệp vụ trong migration; dữ liệu demo chỉ qua `uv run python -m scripts.seed_demo` (tường minh, idempotent, insert-only, từ chối production, không chạy khi startup). Ảnh mẫu chỉ qua `uv run python -m scripts.import_sample_images` (tường minh, idempotent, không ghi đè, từ chối production). Không seed detection/kết quả giả. Không tự sinh cảnh báo lịch sử cho detection có trước alert engine (D08 BE-08); đối soát (nếu PO yêu cầu) phải là lệnh tường minh, idempotent, có dry-run.
- Không kết nối database thật ngoài môi trường được task cho phép. Không dùng production database để test.

## 11. API conventions

- Prefix `/api/v1`; REST theo resource; collection dùng danh từ số nhiều; path lowercase, kebab-case khi phù hợp.
- HTTP method đúng semantics; status code phản ánh kết quả thật; không trả 200 cho lỗi.
- Request/response có typed schema; OpenAPI cập nhật cùng endpoint.
- Date/time: ISO 8601 có offset.
- JSON field naming: **camelCase** (schema kế thừa `src.core.schemas.ApiSchema`). API nghiệp vụ theo [docs/api/API_SPECIFICATION.md](docs/api/API_SPECIFICATION.md) (BE-05 ACCEPTED; BE-06 IMPLEMENTED phần auth + master data); thay đổi contract phải cập nhật tài liệu này và FRONTEND_BACKEND_MAPPING.md.
- Health ngoài prefix: `GET /health/live`, `GET /health/ready` (200/503).

## 12. Response and exception conventions

- Chuẩn chi tiết: [docs/api/RESPONSE_STANDARD.md](docs/api/RESPONSE_STANDARD.md). Không tự thay đổi chuẩn này.
- Error body (`configs/responses.py`): `{"success": false, "detail", "errors"?, "error": {"code", "message", "details", "request_id"}, "meta": {"request_id", "timestamp"}}` + header `X-Request-ID`. `detail`/`errors` là trường frontend đọc (bổ sung ở BE-03).
- Quy ước (D02, ADR-030 — ACCEPTED): success trả trực tiếp typed schema, không wrapper (frontend dùng nguyên body); danh sách trả raw JSON array; field camelCase; enum UPPER_CASE; DELETE thành công trả 204 không body. Pagination: NOT_IMPLEMENTED, chốt tại BE-05 (frontend hiện phân trang phía client).
- Health/readiness không trả tên bucket, endpoint, credential hay thông điệp lỗi nội bộ. Swagger/ReDoc/OpenAPI: bật mặc định ở development/test, tắt mặc định ở production (`API_DOCS_ENABLED` ghi đè tường minh).
- Lỗi nghiệp vụ: raise subclass của `AppException`; không tự dựng error dict.
- Error code ổn định (`UPPER_SNAKE_CASE`); chi tiết nội bộ chỉ vào log; không stack trace hay SQL ra client.
- Không mặc định mọi `IntegrityError` là 409 hay mọi `OperationalError` là 503; phân loại theo nguyên nhân.
- Không dùng broad `except Exception` để che lỗi; nếu bắt rộng thì phải log và re-raise hoặc chuyển thành lỗi có nghĩa.

## 13. Demo Authentication rules

- Không JWT, Refresh Token, OAuth, Keycloak, Redis; không registration, password reset, email verification; không bảng users/roles/permissions/sessions.
- Endpoints (IMPLEMENTED BE-06): `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` (`src/modules/auth/`). Session store chỉ lưu SHA-256 của token; giới hạn đăng nhập sai → 429.
- Token opaque sinh bằng `secrets`; session trong bộ nhớ có expiration; logout vô hiệu hóa session; giới hạn số session và loại bỏ session hết hạn; một worker.
- Credentials chỉ từ environment; so sánh constant-time; không mật khẩu trong source code; không credentials thật hay dữ liệu cá nhân thật.
- Không log token, mật khẩu, Authorization header.
- Chỉ bật khi cấu hình tường minh cho môi trường demo.
- Tài khoản và role demo: 3 tài khoản (mỗi role một, OD-02), ma trận quyền tĩnh `src/modules/auth/accounts.py` theo vai trò PO mô tả ở BE-06 (API_SPECIFICATION §3; OD-16 về quyền cài đặt của TECHNICIAN chờ PO). Không ai có `users:manage`, `demo:reset`. **Không tự đặt thêm.** Không sao chép mật khẩu demo của frontend vào backend hay tài liệu.
- Business modules chỉ phụ thuộc `CurrentUser` và dependency kiểm tra role; không phụ thuộc session store.
- Mọi API thay đổi dữ liệu phải kiểm tra role và phạm vi ở backend. Frontend ẩn nút không phải authorization.
- Định hướng PO (D03; phần authentication **đã triển khai** ở BE-06, phần upload/detection **đã triển khai** ở BE-07): tài khoản demo cấu hình sẵn; access token opaque trong bộ nhớ; không JWT, không refresh token; không quên/đặt lại/đổi mật khẩu; chưa có CRUD user; 3 role `ADMIN`, `FARMER`, `TECHNICIAN`; kiểm tra quyền ở backend; upload ảnh `multipart/form-data`; ảnh lưu thật trong MinIO; detection mode mới cho inference thật.

## 14. AI model and inference rules

- `best.pt` là PyTorch checkpoint chứa **pickle**: chỉ load qua `YoloInferenceEngine` (BE-04): SHA-256 phải khớp `AI_MODEL_SHA256` (mặc định = giá trị đã phê duyệt), Ultralytics offline (`YOLO_OFFLINE`, không auto-install) và restricted `weights_only=True` (`ULTRALYTICS_SAFE_LOAD`). **Không** load bằng `torch.load(weights_only=False)`/full unpickling; không có fallback.
- SHA-256 hiện tại: `eb51ae3ac40b2b6f7d600a84f4396303b13a3572f573a6b7174fef674bd2f59c`. Không sửa, đổi tên, di chuyển, thay thế file; không huấn luyện lại.
- Model quản lý trong `src/infrastructure/inference/`; load một lần trong lifecycle; không load trong router hay mỗi request.
- Inference blocking chạy ngoài event loop; có concurrency limit và timeout.
- Model path cố định từ settings; không cho user cung cấp model path.
- Thiếu checkpoint: báo lỗi rõ ràng; **không** tự download, **không** fallback sang pretrained model, **không** tạo fake detections.
- Không tuyên bố accuracy/benchmark. Quyết định PO (BE-04): model đã được validate/test trong giai đoạn training; backend chỉ kiểm thử chức năng, không đánh giá lại accuracy, không benchmark.
- Đã kiểm chứng tại BE-04: kiến trúc `yolo26n` (thư mục `v3` là phiên bản model, không phải YOLOv3), task `detect`, class `0: ray_chong_canh`, `imgsz=640`, `conf=0.25`, `iou=0.7`, `max_det=300`, CPU. `pestCount` = số detection của class mục tiêu trên một ảnh (không cộng dồn, không tracking).
- Inference thành công với 0 detection là kết quả hợp lệ; inference thất bại luôn raise lỗi, không bao giờ trả danh sách rỗng. Mock inference chỉ dùng trong test.
- BE-07: engine tạo một lần trong lifespan khi `AI_ENABLED=true` (`app.state.inference`), đóng trước khi tắt; `AI_ENABLED=false` → analyze `503 AI_DISABLED`. Monitoring chỉ tính quan sát `VERIFIED`/`ADJUSTED` (`OBSERVATION_STATUSES`); `PENDING` đếm riêng; `REJECTED` không bao giờ là quan sát. Không hardcode số đếm kỳ vọng; test dùng giá trị model trả về.
- BE-08: alert engine chỉ đánh giá quan sát `VERIFIED`/`ADJUSTED` (số đếm = `verified_count` của một ảnh), trong transaction xác nhận, khóa hàng trạm; ngưỡng đọc từ `alert_thresholds` (3 mức `NORMAL`/`WATCH`/`CRITICAL` từ 27/12/2026, DEMO_DEFAULT 0/5/7; `WARNING` chỉ còn cho dữ liệu cũ; không tuyên bố đã kiểm chứng khoa học) — cấu hình thiếu/không hợp lệ → 503, **không** fallback; không tự đóng cảnh báo; nội dung cảnh báo/báo cáo không nêu tên thuốc, liều lượng hay chỉ định phun.
- Docker: image không chứa model; backend mount `./models:/app/models:ro`; runtime có thư viện hệ thống cho OpenCV (`libgl1`, `libglib2.0-0`, `libsm6`, `libice6`, `libx11-6`, `libxext6`, `libxcb1`).
- Ultralytics thay `PIL.Image.open` toàn process khi import: code xử lý ảnh không dựa vào `Image.open` (dùng `image_validation.validate_image`). Rendering dùng font của Pillow (không để Ultralytics tải font).
- Chi tiết: [docs/ai/INFERENCE_ENGINE.md](docs/ai/INFERENCE_ENGINE.md).

## 15. Image storage rules

- Lưu ảnh qua storage adapter; database chỉ lưu metadata và object key; không lưu binary ảnh trong PostgreSQL.
- Bucket private; không public bucket mặc định.
- Object key do backend sinh; không dùng filename của user làm path.
- Kiểm tra nội dung ảnh thật (không chỉ extension); giới hạn kích thước file và kích thước pixel.
- URL ảnh ngắn hạn, sinh khi trả response; không lưu vào database. Trình duyệt đọc ảnh qua `GET /api/v1/images/{token}` (token HMAC-SHA256 ký bằng `IMAGE_URL_SECRET`, BE-07); không expose MinIO; không log full signed URL/token (path được che `<redacted>`). Presigned URL vẫn là năng lực của adapter nhưng không dùng cho trình duyệt.
- Ảnh mẫu (`samples/<sha256>.jpg` + `samples/manifest.json`) không bao giờ bị xóa khi discard: analyze sao chép sang `trap-images/…`.
- Lưu ảnh thành công nhưng DB thất bại: xóa object best-effort và log object key.
- Storage bootstrap là **non-destructive** (AUD-054): tạo bucket thiếu ở dạng private; giữ nguyên bucket private có sẵn; bucket có sẵn với policy cấp quyền → từ chối và yêu cầu admin xử lý tường minh. Không bao giờ tự xóa/ghi đè bucket policy, xóa object hay bucket, sửa policy ngoài phạm vi dự án hoặc đổi secret của app user có sẵn. Không tạo public policy trên bucket development.
- Adapter giới hạn số blocking SDK call đồng thời ≤ `MINIO_MAX_CONCURRENCY` (AUD-055). Cancellation/timeout **không** dừng SDK call đang chạy; call đó giữ slot tới khi kết thúc. Stream phải được tiêu thụ trong `contextlib.aclosing(...)` để trả connection khi dừng sớm.

## 16. Logging rules

- Loguru; development: console có màu, dễ đọc; triển khai: console phù hợp Docker; log level cấu hình được.
- Mọi request có request ID.
- **Không** log: secrets, mật khẩu, token, Authorization header, toàn bộ request body, nội dung ảnh.
- Lỗi 5xx: log traceback ở server; response chỉ có thông điệp an toàn.

## 17. Testing requirements

- Lớp test: `tests/unit` (business logic, schema, utils; mock external khi phù hợp), `tests/integration` (FastAPI app, PostgreSQL thật trong môi trường cô lập, Alembic, storage adapter, inference khi checkpoint đã kiểm chứng), `tests/e2e` (auth flow, workflow nghiệp vụ, upload, detection, frontend compatibility).
- Không dùng production database; không dùng dữ liệu khách hàng thật.
- **Không** tuyên bố integration test PASS nếu chỉ dùng mocks.
- Mọi test report phân biệt **MOCKED**, **REAL**, **NOT_EXECUTED**.
- Không chạy test chưa được kiểm tra side effects (kết nối DB thật, ghi dữ liệu, gọi dịch vụ ngoài).
- Markers (`pytest.ini`): `unit`, `mocked_integration` (mặc định khi chạy `uv run pytest`), `real_postgresql` (gồm schema/migration tests BE-05: `tests/integration/test_database_schema_real.py`; API master data + seed BE-06: `tests/integration/test_master_data_api_real.py`), `real_minio`, `real_http`, `docker_integration`, `real_model` (checkpoint thật + `datasets/test/images`; BE-04 không cần dịch vụ; BE-07 detection: `tests/integration/test_detection_api_real.py` + `real_postgresql`/`real_minio`, `tests/e2e/test_detection_http_real.py` + `real_http`), fault injection BE-07 (`tests/integration/test_detection_faults_real.py`: PostgreSQL + MinIO thật, chỉ detector là giả), module nghiệp vụ BE-08 (`tests/integration/test_business_api_real.py`: `real_postgresql` + `real_minio`, detector giả để điều khiển số đếm; `tests/e2e/test_business_http_real.py`: `real_http` + `real_model`, luồng nghiệp vụ đầy đủ với model thật) (chọn bằng `-m`). Test thật chỉ dùng stack cô lập `agriguard-test` + `.env.test`; thiếu hạ tầng thì **FAIL**, không skip.
- Test isolation (AUD-057, `tests/support.py`): test thật chỉ đọc cấu hình từ file test tường minh (`.env.test` hoặc `AGRIGUARD_TEST_ENV_FILE`), không fallback sang OS environment hay `.env` development. Guard fail ngay nếu thiếu key, `APP_ENV` khác `test`, host không phải localhost, port khác compose test, tên DB/user/bucket không chứa `test`, hoặc giá trị trùng `.env` development. Subprocess/Docker chỉ nhận giá trị test (không kế thừa OS env). Không tự thêm cách khác để trỏ test sang dịch vụ thật.

## 18. Security requirements

- Không đưa secrets, credentials, token hay thông tin nội bộ nhạy cảm vào code, tài liệu, log hay báo cáo; che giá trị nhạy cảm khi báo cáo.
- Không gửi dữ liệu của dự án ra dịch vụ bên ngoài khi không được yêu cầu.
- CORS chỉ allowlist origin cụ thể; không `*`.
- Authorization luôn kiểm tra ở backend.
- Không thực thi code chưa kiểm tra side effects; không deserialize file không tin cậy.
- Backend demo cần HTTPS vì frontend chạy trên HTTPS.

## 19. Git rules

- **Không** `git add`, commit, push, tạo/sửa remote, rewrite history trừ khi PO yêu cầu rõ ràng trong task.
- Không commit `.env`, secrets, model weights (vẫn git-ignore; cách lưu trữ/phân phối model chưa quyết định), `datasets/`, `artifacts/`, dữ liệu runtime.
- Không revert hoặc ghi đè thay đổi ngoài phạm vi có thể do PO thực hiện; báo cáo thay vì sửa.

## 20. Task execution workflow

**Trước mỗi task:**

1. Đọc AGENTS.md và tài liệu kiến trúc liên quan.
2. Kiểm tra repository state: `git status`, Python/uv version, `uv lock --check`.
3. Tạo checksum snapshot **ngoài repository**; kiểm tra SHA-256 của `best.pt`.
4. Xác định allowed scope (file được sửa/tạo) và acceptance criteria.
5. Kiểm tra prerequisites và dependencies của task.

**Trong task:**

- Chỉ sửa file thuộc phạm vi; cần file ngoài phạm vi → dừng và báo cáo.
- Không mở rộng scope; không tự thay đổi ADR.
- Không bỏ qua test failures; không dùng fake results để báo PASS.
- Không tự động chuyển sang task tiếp theo.

**Sau mỗi task:**

- Chạy quality checks phù hợp (mục 21).
- Đối chiếu checksum trước/sau; xác nhận không thay đổi ngoài phạm vi.
- Báo cáo: files changed, test evidence (MOCKED/REAL/NOT_EXECUTED), unresolved findings, acceptance criteria, blockers.
- Báo cáo **Execution Gate** và **Backend Readiness Gate** riêng biệt.
- Dừng và chờ PO review.

## 21. Quality gates

```bash
uv lock --check
uv run ruff check --no-cache .
uv run ruff format --check --no-cache .
uv run mypy
uv pip check
uv run pytest                       # unit + mocked
uv run pytest -m ""                 # tất cả (cần stack agriguard-test)
```

- Code mới hoặc file được remediation phải pass Ruff check, Ruff format và mypy strict.
- Không dùng `noqa`, `type: ignore`, blanket ignore hay nới cấu hình để che lỗi. Nếu buộc phải suppress: chỉ một dòng cụ thể, kèm error code và lý do được ghi nhận.
- `[tool.mypy] files` = `configs`, `src`, `tests`, `alembic/env.py`, `alembic/versions` (mở rộng ở BE-03).
- Từ BE-03: toàn repository PASS Ruff check, Ruff format và mypy strict; giữ nguyên trạng thái này.

## 22. Definition of Done

Một task chỉ DONE khi:

- Mọi acceptance criteria PASS có evidence.
- Chỉ các file trong phạm vi thay đổi; source ngoài phạm vi, `uv.lock`/`pyproject.toml` (nếu không thuộc phạm vi) và `best.pt` không đổi.
- Quality gates phù hợp PASS cho phần đã thay đổi.
- Tests (nếu có) được báo cáo đúng MOCKED/REAL/NOT_EXECUTED.
- Tài liệu liên quan (ADR, roadmap, structure) được cập nhật nếu task thay đổi chúng và được phép sửa.
- Không commit/push trừ khi được yêu cầu.
- PO đã review.

## 23. Stop conditions

Dừng ngay và báo cáo PO khi:

- Checksum `best.pt` không khớp giá trị đã ghi nhận.
- Cần sửa file ngoài allowed scope.
- Cần dependency chưa được phê duyệt.
- Một ADR không khả thi hoặc tài liệu mâu thuẫn nhau.
- Thao tác có thể kết nối database/dịch vụ thật, chạy migration, load model hoặc thay đổi dữ liệu ngoài phạm vi cho phép.
- Phát hiện secrets hoặc dữ liệu nhạy cảm trong repository.
- Hoàn thành task — không tự động bắt đầu task tiếp theo.
