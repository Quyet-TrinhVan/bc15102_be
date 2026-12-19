# Project Structure — AgriGuard AI Backend

Tài liệu mô tả cấu trúc hiện tại, cấu trúc mục tiêu, trách nhiệm từng package và quy tắc tạo file, đặt tên, import.

Liên quan: [ARCHITECTURE.md](ARCHITECTURE.md), [ADR.md](ADR.md), [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md), [AGENTS.md](../../AGENTS.md).

## 1. Trạng thái

| Trạng thái | Ý nghĩa |
|---|---|
| EXISTING | Đã có trước BE-03 và giữ nguyên |
| IMPLEMENTED | Được tạo hoặc viết lại trong BE-03 |
| VERIFIED | IMPLEMENTED và đã kiểm chứng bằng test/runtime thật trong BE-03 |
| PLANNED | Sẽ tạo trong task đã xác định (BE-04 → BE-10) |
| DEFERRED | Chỉ tạo sau BE-05 khi đã có contract và thiết kế; danh sách có thể thay đổi |
| BLOCKED | Không thể tạo vì thiếu điều kiện (hiện không có) |

## 2. Current structure (sau BE-06)

```
bc15102_be/
├── .dockerignore               VERIFIED  (allowlist: chỉ code + lock vào image)
├── .env.example                VERIFIED  (placeholder an toàn; .env/.env.test bị git ignore)
├── .gitignore                  EXISTING
├── .python-version             EXISTING  (3.12)
├── AGENTS.md                   IMPLEMENTED (cập nhật BE-03)
├── Dockerfile                  VERIFIED  (python 3.12.13 + uv 0.11.7 pin digest, non-root, 1 worker)
├── README.md                   IMPLEMENTED (chỉ lệnh đã kiểm chứng)
├── alembic.ini                 VERIFIED  (không chứa URL; ruff post-write hooks)
├── alembic/
│   ├── env.py                  VERIFIED  (URL từ settings; online/offline)
│   ├── script.py.mako          EXISTING
│   └── versions/
│       └── *_baseline.py       VERIFIED  (revision rỗng, không tạo bảng)
├── compose.yaml                VERIFIED  (backend, postgres, minio + storage-bootstrap one-shot)
├── configs/
│   ├── settings.py             VERIFIED  (viết lại cho AgriGuard)
│   ├── database.py             VERIFIED  (Database: engine, session không auto-commit, health)
│   ├── responses.py            VERIFIED  (error body tương thích frontend)
│   ├── exceptions.py           VERIFIED  (ErrorCode AgriGuard, AppException)
│   ├── exceptions_handler.py   VERIFIED
│   └── logging_settings.py     VERIFIED
├── docker/
│   └── backend-entrypoint.sh   VERIFIED  (chỉ `exec "$@"`, không auto-migration)
├── docs/
│   ├── api/RESPONSE_STANDARD.md IMPLEMENTED
│   ├── ai/INFERENCE_ENGINE.md  IMPLEMENTED (BE-04)
│   └── architecture/*.md       IMPLEMENTED (cập nhật BE-03, BE-03.1, BE-04)
├── datasets/test/images/       EXISTING  (git-ignored; 10 ảnh test do PO cung cấp — BE-04)
├── artifacts/be04/             GENERATED (git-ignored; output của validate_inference)
├── models/yolo/v3/best.pt      VERIFIED  (git-ignored; load restricted khi SHA-256 khớp — BE-04)
├── scripts/model_validation/   IMPLEMENTED (BE-04; validate_inference.py — tooling, không thuộc runtime)
├── scripts/seed_demo.py        VERIFIED  (BE-06; seed demo tường minh, idempotent, từ chối production —
│                                         `uv run python -m scripts.seed_demo`)
├── pyproject.toml              IMPLEMENTED (+minio; +torch/torchvision CPU, ultralytics, pillow tại BE-04; mypy files gồm scripts)
├── pytest.ini                  VERIFIED
├── src/
│   ├── main.py                 VERIFIED  (create_app, lazy `app`)
│   ├── api/
│   │   ├── router.py           VERIFIED
│   │   └── routes/health.py, info.py   VERIFIED
│   ├── core/
│   │   ├── security.py         VERIFIED  (BE-06; CurrentUser, Permission, Authenticator, require_permission)
│   │   ├── ids.py              VERIFIED  (BE-06; id chuỗi số ↔ BIGINT: parse_path_id, EntityId)
│   │   ├── dependencies.py     VERIFIED
│   │   ├── lifespan.py         VERIFIED
│   │   ├── request_context.py  VERIFIED
│   │   ├── schemas.py          VERIFIED  (ApiSchema camelCase)
│   │   ├── streaming.py        VERIFIED  (BE-08; ClosingStreamingResponse — ảnh, tệp báo cáo)
│   │   └── middleware/request_id.py    VERIFIED
│   ├── db/
│   │   ├── base.py             VERIFIED  (Base + naming convention)
│   │   ├── errors.py           VERIFIED  (BE-06; tên constraint / SQLSTATE của IntegrityError)
│   │   └── models/             VERIFIED  (BE-05: registry `__init__.py`; `enums`, `common`, `farms`,
│   │                                     `stations`, `detections`, `alerts`, `journals`, `operations` — 20 bảng
│   │                                     sau BE-06: + `notification_reads`)
│   ├── infrastructure/storage/ VERIFIED  (minio_storage, bootstrap, keys, schemas, exceptions)
│   ├── modules/                VERIFIED  (BE-06, BE-07, BE-08)
│   │   ├── common.py                     LOCAL_TZ, mức rủi ro, lỗi gắn field, activity
│   │   ├── auth/               accounts, sessions, service, schemas, dependencies, router
│   │   ├── users/              router (chỉ đọc users/roles; dùng service công khai của auth)
│   │   ├── farms/              schemas, repository, service, router (vùng + vườn)
│   │   ├── plots/              schemas, repository, service, router
│   │   ├── stations/           schemas, snapshot_schemas (BE-08), repository, service, router (trạm, cấu hình, phiên bẫy)
│   │   ├── detections/         VERIFIED (BE-07) samples (catalog MinIO), schemas, repository, service, router
│   │   ├── monitoring/         VERIFIED (BE-07) schemas, repository (LAG theo phiên bẫy), service, router
│   │   ├── images/             VERIFIED (BE-07) tokens (HMAC; phạm vi `attachments/` BE-08), service (ImageUrlService), dependencies, router
│   │   ├── settings/           VERIFIED (BE-08) schemas, repository, service (AlertConfig, ngưỡng hợp lệ), router
│   │   ├── notifications/      VERIFIED (BE-08) schemas, repository (notification_reads), service, router
│   │   ├── attachments/        VERIFIED (BE-08) schemas, service (AttachmentStore → MinIO), upload (multipart)
│   │   ├── alerts/             VERIFIED (BE-08) engine, repository, views, schemas, detail_schemas, service, router
│   │   ├── journals/           VERIFIED (BE-08) schemas, repository, views, service, router
│   │   ├── maintenance/        VERIFIED (BE-08) schemas, service, router
│   │   └── reports/            VERIFIED (BE-08) schemas, repository, builder, export (CSV), service, router
│   └── utils/                  VERIFIED  (BE-06: clock.py — đồng hồ UTC tiêm được; text.py — tìm kiếm
│                                          không dấu như frontend; BE-08: safe_file_name)
├── alembic/versions/           VERIFIED  (baseline `b78b5f088d47` + business schema `409f024fc5ef` — BE-05
│                                         + corrective `7c3e91d2a4b6` OD-09/OD-12 — BE-06)
├── scripts/                    VERIFIED  (seed_demo.py — BE-06; import_sample_images.py — BE-07; model_validation/ — BE-04)
├── backups/                    LOCAL     (git-ignored, quyền 700/600; dump database — D10, BE-07)
├── tests/                      VERIFIED  (unit, integration, e2e, fixtures, support.py; số test: báo cáo BE-08)
└── uv.lock                     IMPLEMENTED (91 packages; + python-multipart 0.0.37 — BE-07)
```

## 3. Target structure

```
src/
├── core/security.py                VERIFIED  BE-06
├── modules/                        auth/ users/ farms/ plots/ stations/ VERIFIED (BE-06);
│   ├── detections/ monitoring/ images/   VERIFIED BE-07
│   └── alerts/ journals/ maintenance/ attachments/ reports/ settings/ notifications/   VERIFIED BE-08
├── infrastructure/inference/       VERIFIED  BE-04 (engine độc lập) / BE-07 (tích hợp application)
└── utils/                          chỉ khi có helper thật
docs/api/                           IMPLEMENTED BE-05 (API_SPECIFICATION, FRONTEND_BACKEND_MAPPING, DETECTION_WORKFLOW)
                                    + FRONTEND_INTEGRATION_CHECKLIST (BE-08)
```

Danh sách business modules là **dự kiến**. Preliminary frontend audit (BE-03) cho thấy frontend dùng các nhóm: auth/users/roles, regions, farms, plots, stations, detections, monitoring, activities, alerts, journals, reports, settings, notifications. BE-05 chốt nhóm endpoint theo các nhóm này (ID AUTH/USR/ROLE, REG/FARM/PLOT, STA, DET, MON, ALT, JRN, RPT, SET, NTF trong [API_SPECIFICATION.md](../api/API_SPECIFICATION.md)); tên package module tạo khi triển khai, không tạo package rỗng trước.

## 4. Responsibility của từng package

| Package | Trách nhiệm | Không được |
|---|---|---|
| `configs/` | Settings (Pydantic Settings v2), `Database` (engine/session/health), error body, exception catalog + handlers, logging setup | Import `src.*` (router, module, model); chứa business logic |
| `alembic/` | Migration environment và revision scripts | Chạy khi import; dùng URL ngoài settings đã validate |
| `src/main.py` | App factory, lifespan (setup logging, DB engine, inference model nếu bật), đăng ký middleware, exception handlers, routers | Chứa business logic; chạy migration; `create_all()` |
| `src/api/` | Gom routers của các module vào `/api/v1`; dependency dùng chung ở mức HTTP | Truy vấn DB; business logic |
| `src/core/` | Thành phần cross-cutting: middleware (request ID, access log), lifespan, dependencies dùng chung, `ApiSchema`, security context (`CurrentUser`, kiểm tra role — BE-06) | Phụ thuộc vào module nghiệp vụ cụ thể |
| `src/db/` | `Base` + naming convention (`src/db/base.py`); ORM models tập trung tại `src/db/models/` và registry để Alembic nhận metadata | HTTP logic; business workflow |
| `src/modules/<module>/` | Router, schemas, service, repository của một nghiệp vụ | Import router của module khác; truy cập repository của module khác |
| `src/infrastructure/storage/` | MinIO adapter, object key, bootstrap một lần | HTTP endpoints; business rule |
| `src/infrastructure/inference/` | Load YOLO model, tiền/hậu xử lý ảnh, chạy inference | HTTP endpoints; nhận model path từ user |
| `src/utils/` | Helper thuần (không I/O, không business rule) | Trở thành "thùng rác" cho code không rõ chỗ |
| `tests/` | unit / integration / e2e / fixtures | Dùng production database hay dữ liệu thật |

### Cấu trúc bên trong một business module (khi được tạo)

```
src/modules/<module>/
├── __init__.py
├── router.py        # FastAPI APIRouter: HTTP, validation, DI, auth check, status code, OpenAPI
├── schemas.py       # Pydantic v2: <Entity>CreateRequest, <Entity>UpdateRequest,
│                    #   <Entity>DetailResponse, <Entity>ListItemResponse, <Entity>QueryParams
├── service.py       # Business logic, transaction boundary
├── repository.py    # SQLAlchemy queries; không commit
└── dependencies.py  # (tùy chọn) dependency riêng của module
```

ORM models của module nằm tại `src/db/models/<module>.py`, **không** nằm trong `src/modules/<module>/`.

## 5. File creation strategy

1. Chỉ tạo file khi task hiện tại cần đến nó và có nội dung thật.
2. Không tạo hàng loạt placeholder, dummy service, empty class hay module nghiệp vụ rỗng.
3. `__init__.py` chỉ chứa docstring hoặc re-export tối thiểu; không có runtime side effect.
4. Không tạo package chỉ để che lỗi import. (`src/db/models/__init__.py` được tạo ở BE-03 với registry thật cho Alembic.)
5. Mỗi file mới phải pass `ruff check`, `ruff format --check`, và mypy strict khi package đó được đưa vào phạm vi mypy.
6. Không di chuyển codebase cũ trong `configs/` vào `src/` trừ khi có task được phê duyệt.

## 6. Naming conventions

| Đối tượng | Quy ước | Ví dụ |
|---|---|---|
| Package / module Python | `snake_case`, ngắn | `stations`, `repository.py` |
| Class | `PascalCase` | `StationService` |
| Function / biến | `snake_case` | `get_station_by_id` |
| Hằng số | `UPPER_SNAKE_CASE` | `MAX_UPLOAD_BYTES` |
| Settings field | `UPPER_SNAKE_CASE` = tên biến môi trường | `DB_HOST`, `MINIO_ENDPOINT` |
| Pydantic schema | `<Entity><Purpose>` | `StationCreateRequest`, `StationListItemResponse` |
| ORM model | Danh từ số ít `PascalCase` | `Station` |
| Bảng database | `snake_case` số nhiều | `stations` |
| Error code | `UPPER_SNAKE_CASE`, ổn định | `STATION_NOT_FOUND` |
| URL path | lowercase, kebab-case, danh từ số nhiều | `/api/v1/trap-images` |
| Alembic revision | `<yyyymmdd>_<rev>_<slug>` (theo `alembic.ini`) | `20261218_b78b5f088d47_baseline` |
| Test file | `test_<subject>.py` | `test_station_service.py` |

JSON field naming: **camelCase** (frontend TypeScript interfaces dùng camelCase — xác nhận ở preliminary audit BE-03). Schema kế thừa `src.core.schemas.ApiSchema` (alias camelCase, nhận cả snake_case khi input).

## 7. Import conventions

- Absolute imports từ root package: `from configs.settings import ...`, `from src.modules.stations.service import ...`.
- Không wildcard import (`from x import *`).
- Không sửa `sys.path` trong code. Ứng dụng và công cụ chạy từ repository root (project là uv virtual project, không cài đặt như package).
- Thứ tự import do Ruff (`I`) quản lý; `configs`, `src`, `tests` là first-party; `alembic` là third-party (thư mục local `alembic/` không phải package).
- Không import có side effect nặng ở module level (không kết nối DB/storage, không load model).

## 8. Module dependency rules

```mermaid
flowchart TD
    Router["router.py"] --> Service["service.py"]
    Router --> Schemas["schemas.py"]
    Router --> Deps["dependencies / src.core security"]
    Service --> Repo["repository.py"]
    Service --> Infra["src.infrastructure adapters"]
    Repo --> ORM["src.db.models"]
    Repo --> Session["AsyncSession"]
    ORM --> Base["src.db.base Base"]
    Infra --> Settings["configs.settings"]
```

| Từ | Được phụ thuộc vào | Không được phụ thuộc vào |
|---|---|---|
| Router | Service, Schemas, Dependencies, `src.core` | Repository, ORM query, AsyncSession commit, storage SDK, model loader |
| Service | Repository, Infrastructure adapters, Schemas, exceptions | FastAPI `Request`/`Response` (trừ khi thật sự cần), Router |
| Repository | ORM models, AsyncSession | Service, Router, Infrastructure |
| Infrastructure | External SDK, Settings, `configs.exceptions` | Router, Service, ORM |
| ORM models | `src.db.base.Base` | Service, Router, Schemas |
| `configs/` | Thư viện chuẩn và third-party | `src.*` |
| Module A | Service công khai của module B (khi cần) | Router hoặc repository của module B |

Quy tắc chung:

- Không circular imports.
- Không tạo abstraction/generic repository "để dùng sau". Chỉ tạo interface khi cần cô lập external dependency để kiểm thử (ví dụ storage, inference).
- Business modules phụ thuộc vào `CurrentUser` và dependency kiểm tra role dùng chung, **không** phụ thuộc vào session store của Demo Authentication (ADR-029).
