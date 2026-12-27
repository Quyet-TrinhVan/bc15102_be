# Architecture — AgriGuard AI Backend

> **Trạng thái tài liệu:** viết tại BE-02, cập nhật tại BE-03, BE-03.1, BE-04.
> Sau BE-03 backend **khởi động được** và kết nối hạ tầng thật: FastAPI application, PostgreSQL (SQLAlchemy async), Alembic (baseline rỗng), MinIO (adapter + bootstrap), health/readiness, error handling, logging, request ID, Docker Compose. BE-04 bổ sung YOLO inference engine độc lập (`src/infrastructure/inference/`), kiểm thử chức năng trên model thật. BE-05 bổ sung business schema (ORM tại `src/db/models/`, migration `409f024fc5ef`) và contract API ([DATABASE_DESIGN.md](DATABASE_DESIGN.md), [API_SPECIFICATION.md](../api/API_SPECIFICATION.md)). BE-06 bổ sung migration sửa `7c3e91d2a4b6` (OD-09/OD-12; 20 bảng, đã apply trên test và development DB), Demo Authentication (`src/core/security.py`, `src/modules/auth/`), users/roles chỉ đọc và master data (`src/modules/{farms,plots,stations}/`: router → service → repository), cùng lệnh seed tường minh `scripts/seed_demo.py`. BE-07 bổ sung tích hợp inference vào application (engine trong lifespan, `AI_ENABLED`), module `src/modules/{detections,monitoring,images}/` (analyze multipart/ảnh mẫu, confirm, discard, monitoring tính từ kết quả đã xác minh, proxy ảnh token ký ngắn hạn), lệnh `scripts/import_sample_images.py` và Docker runtime có AI (mount model read-only). BE-08 bổ sung toàn bộ module nghiệp vụ `src/modules/{alerts,journals,maintenance,attachments,reports,settings,notifications}/`: alert engine chạy trong transaction xác nhận detection (một cảnh báo mở mỗi trạm, nâng mức tại chỗ, không tự đóng), vòng đời cảnh báo, nhật ký (thay tấm bẫy qua phiên bẫy), bảo trì, ảnh đính kèm trong MinIO private, báo cáo CSV lưu bucket `reports`, cài đặt/ngưỡng, thông báo theo tài khoản; `latestRecord`/`latestImage` cho snapshot trạm — không migration, không dependency mới. **Chưa có**: tích hợp frontend (BE-09), đồng bộ thiết bị vật lý (DEFERRED), triển khai public (BE-10).
> Mọi thành phần ghi PLANNED/DEFERRED/PROPOSED là thiết kế, **không** phải hệ thống đã triển khai. Số hiệu task theo roadmap mới BE-00 → BE-10.

Liên quan: [ADR.md](ADR.md), [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md), [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md), [AGENTS.md](../../AGENTS.md).

## 1. Project context

AgriGuard AI giám sát rầy chổng cánh trên cây có múi qua trạm bẫy dính thông minh, camera và mô hình object detection (YOLO).

- Frontend (`bc15102_fe`, React + Vite) đã triển khai trên Cloudflare tại `https://agriguard-ai.agriguard.workers.dev`, hiện dùng mock services và mock data.
- Backend (`bc15102_be`) sẽ thay mock services bằng REST API thực tế.
- Mục tiêu: **bản demo hoạt động thực tế**, không phải hệ thống enterprise. Thứ tự ưu tiên: correctness → simplicity → frontend compatibility → maintainability → reproducibility → security phù hợp phạm vi demo.

## 2. System scope

**Trong phạm vi demo (chốt contract tại BE-05):** Demo Authentication, dashboard, farms/plots, monitoring stations, trap images, AI detection, pest monitoring, alerts, farm journals, reports, settings.

**Ngoài phạm vi giai đoạn demo:** authentication chuẩn (JWT/OAuth/Keycloak), registration, password reset, email, multi-tenant, Redis, Celery, horizontal scaling, huấn luyện lại model.

## 3. Current architecture (thực tế sau BE-03)

| Thành phần | Trạng thái | Ghi chú |
|---|---|---|
| `configs/settings.py` | VERIFIED | Settings AgriGuard; `get_settings()` cache; không đọc env tại import time |
| `configs/database.py` | VERIFIED | `Database`: engine (pool, connect timeout, `application_name`), session không auto-commit, `check_health()` có timeout và phân loại lỗi (AUD-001, AUD-011 đã xử lý) |
| `configs/responses.py`, `exceptions.py`, `exceptions_handler.py` | VERIFIED | Error body tương thích frontend; error codes AgriGuard; DB/storage errors phân loại theo nguyên nhân |
| `configs/logging_settings.py` | VERIFIED | Loguru một sink stdout; Uvicorn/SQLAlchemy/Alembic chuyển qua Loguru; JSON tùy chọn |
| `alembic/` | VERIFIED | URL từ settings; online/offline; revision `baseline` rỗng (AUD-002 đã xử lý) |
| `src/main.py`, `src/api/`, `src/core/` | VERIFIED | `create_app()`, lifespan, request ID middleware, `/health/*`, `/api/v1/info` (AUD-004 đã xử lý) |
| `src/db/` | VERIFIED | `Base` + naming convention; registry chưa có model |
| `src/infrastructure/storage/` | VERIFIED | MinIO adapter, presigned URL, bootstrap |
| Docker | VERIFIED | `Dockerfile` non-root, `compose.yaml` (backend, postgres, minio, storage-bootstrap) |
| `src/infrastructure/inference/` | VERIFIED (BE-04 engine; BE-07 tích hợp) | Image validation, `YoloInferenceEngine`, schemas, rendering; engine tạo/đóng trong lifespan khi `AI_ENABLED=true` (`app.state.inference`), readiness check `ai` |
| `src/modules/detections/`, `monitoring/`, `images/` | VERIFIED (BE-07, REAL) | Router → service → repository/adapter; analyze/confirm/discard với transaction + bồi hoàn object; monitoring LAG theo phiên bẫy; `ImageUrlService` + `GET /api/v1/images/{token}` |
| `models/yolo/v3/best.pt` | VERIFIED (BE-04) | `yolo26n`, task `detect`, class `0: ray_chong_canh`; load restricted khi SHA-256 khớp |

```mermaid
flowchart LR
    Client["Client / Frontend"] --> RID["RequestIDMiddleware"]
    RID --> CORS["CORSMiddleware"]
    CORS --> UEM["UnhandledExceptionMiddleware"]
    UEM --> Routes["/health/live, /health/ready, /api/v1/info"]
    Routes --> DB["configs.database.Database"]
    Routes --> ST["src.infrastructure.storage.MinioStorage"]
    DB --> PG[("PostgreSQL 16")]
    ST --> MinIO[("MinIO - private buckets")]
    Lifespan["src.core.lifespan"] -.->|"tạo / đóng"| DB
    Lifespan -.->|"tạo / đóng"| ST
```

## 4. Target architecture

Modular monolith (ADR-005): một process FastAPI, một worker (ADR-028), các business module trong `src/modules/`, persistence qua SQLAlchemy async + PostgreSQL, object storage qua adapter, inference YOLO in-process (ADR-017, ACCEPTED tại BE-08).

### 4.1 System context diagram (PLANNED)

```mermaid
flowchart LR
    User["Người dùng demo - trình duyệt"]
    FE["Frontend React + Vite - Cloudflare Workers"]
    BE["AgriGuard AI Backend - FastAPI"]
    DB[("PostgreSQL")]
    OS[("Object Storage - MinIO, PROPOSED")]
    Model["YOLO checkpoint best.pt - file cục bộ"]
    Station["Trạm bẫy / camera - nguồn ảnh, cơ chế chưa chốt"]

    User --> FE
    FE -->|"HTTPS REST /api/v1"| BE
    BE --> DB
    BE --> OS
    BE -->|"load một lần trong lifespan"| Model
    Station -.->|"upload ảnh, chưa chốt"| BE
```

BE-05: ảnh do người dùng upload qua frontend (`POST /api/v1/detections/analyze`, `multipart/form-data`); thiết bị tự upload / đồng bộ trạm DEFERRED (OD-04). Frontend hiện gửi data URL trong JSON — cần ADAPT ở BE-09 ([FRONTEND_BACKEND_MAPPING.md](../api/FRONTEND_BACKEND_MAPPING.md)).

### 4.2 Backend component diagram (PLANNED)

```mermaid
flowchart TB
    subgraph App["FastAPI process - 1 worker"]
        MW["Middleware: request ID, access log, CORS"]
        EH["Exception handlers - configs.exceptions_handler"]
        API["src.api router /api/v1"]
        subgraph Modules["src.modules - DEFERRED"]
            Auth["auth - Demo Authentication"]
            Biz["farms, stations, monitoring, detections, alerts, journals, reports, dashboard, settings"]
        end
        Core["src.core security: CurrentUser, role check"]
        Repo["Repositories"]
        Storage["src.infrastructure.storage"]
        Inference["src.infrastructure.inference"]
        SessionStore["Demo session store - in-memory"]
    end
    DB[("PostgreSQL")]
    OS[("Object Storage")]
    Ckpt["best.pt"]

    MW --> API
    API --> Auth
    API --> Biz
    Biz --> Core
    Auth --> SessionStore
    Core --> Auth
    Biz --> Repo
    Biz --> Storage
    Biz --> Inference
    Repo --> DB
    Storage --> OS
    Inference --> Ckpt
    EH -.-> MW
```

`Core --> Auth` biểu diễn việc dependency `CurrentUser` được auth module cung cấp; business modules **không** import session store (ADR-029).

### 4.3 Layer dependency diagram

```mermaid
flowchart TD
    HTTP["HTTP Request"] --> Middleware
    Middleware --> Router
    Router --> Service
    Service --> Repository
    Service --> Infrastructure
    Repository --> Database[("PostgreSQL")]
    Infrastructure --> Storage[("Object Storage")]
    Infrastructure --> Engine["AI Engine"]
    Router --> Response["HTTP Response"]
```

| Layer | Chịu trách nhiệm | Không được |
|---|---|---|
| Router | HTTP request/response, Pydantic validation, dependency injection, auth/role check, status code, OpenAPI | Query DB trực tiếp, commit, load model, gọi storage SDK, business logic phức tạp |
| Service | Business logic, business validation, transaction boundary, điều phối repository/adapter, authorization theo phạm vi dữ liệu | Phụ thuộc FastAPI `Request`/`Response` khi không cần |
| Repository | SQLAlchemy queries, persistence, filter, sort, pagination, ORM mapping | Business logic, commit (được `flush`) |
| Infrastructure | Object storage, model loading, xử lý ảnh, inference, external adapters | HTTP endpoints |
| Schema | Pydantic v2: CreateRequest, UpdateRequest, DetailResponse, ListItemResponse, QueryParams | Trả ORM object trực tiếp ra API |
| ORM | Mapping tập trung tại `src/db/models/` | Thay thế request schema; chứa business workflow hay HTTP logic |

## 5. Request lifecycle (PLANNED)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant M as Middleware
    participant R as Router
    participant D as Dependencies
    participant S as Service
    participant P as Repository
    participant DB as PostgreSQL
    C->>M: HTTP request
    M->>M: Gán request ID, bắt đầu access log
    M->>R: Chuyển request
    R->>D: Validate schema, lấy CurrentUser, AsyncSession
    D-->>R: CurrentUser, session
    R->>S: Gọi use case với dữ liệu đã validate
    S->>P: Query hoặc persist
    P->>DB: SQL
    DB-->>P: Rows
    P-->>S: ORM objects
    S-->>R: Kết quả nghiệp vụ
    R-->>M: Response schema - không phải ORM object
    M-->>C: JSON + header X-Request-ID
```

## 6. Demo Authentication flow (ADR-012, ADR-028, ADR-029 — IMPLEMENTED tại BE-06)

Provisional contract: `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout`. Danh sách tài khoản và role lấy từ frontend audit (chốt tại BE-05; triển khai BE-06).

Định hướng PO (D03, BE-03.1 — DEFERRED, chưa triển khai): tài khoản demo cấu hình sẵn; access token opaque trong bộ nhớ; không JWT/refresh token; không quên/đặt lại/đổi mật khẩu; chưa CRUD user; 3 role `ADMIN`, `FARMER`, `TECHNICIAN`; kiểm tra quyền ở backend.

```mermaid
sequenceDiagram
    autonumber
    participant FE as Frontend
    participant A as Auth router
    participant S as Demo auth service
    participant Store as In-memory session store
    FE->>A: POST /api/v1/auth/login - username, password
    A->>S: authenticate
    S->>S: So sánh constant-time với credentials từ environment
    alt Hợp lệ
        S->>Store: Tạo session - token ngẫu nhiên, user, role, expires_at
        Store-->>S: token
        S-->>A: token, thông tin user
        A-->>FE: 200 - token, user
    else Không hợp lệ
        S-->>A: Lỗi INVALID_CREDENTIALS
        A-->>FE: 401 error envelope
    end
    FE->>A: GET /api/v1/auth/me - Authorization Bearer token
    A->>Store: Tra cứu token, kiểm tra hết hạn
    alt Session còn hạn
        Store-->>A: CurrentUser
        A-->>FE: 200 - user
    else Không có hoặc hết hạn
        A-->>FE: 401 error envelope
    end
    FE->>A: POST /api/v1/auth/logout - Authorization Bearer token
    A->>Store: Xóa session
    A-->>FE: Thành công
```

Quy tắc:

- Token: opaque, sinh bằng `secrets` (ví dụ `secrets.token_urlsafe(32)`); không JWT; không log token.
- Session store: dict trong bộ nhớ, có TTL, giới hạn số session, loại bỏ session hết hạn (và session cũ nhất khi vượt giới hạn); một worker.
- Credentials: chỉ từ environment; không có trong source code; không dùng credentials thật.
- Chỉ bật khi cấu hình tường minh cho môi trường demo (`DEMO_AUTH_ENABLED`, hiện bị khóa ở `false` vì chưa triển khai).
- Transport đề xuất: header `Authorization: Bearer <token>` (frontend và backend khác domain nên cookie cần `SameSite=None; Secure`). Preliminary audit BE-03: frontend gửi `Authorization: Bearer <accessToken>` và lưu `AuthSession` trong localStorage/sessionStorage — chốt tại BE-05.
- Business modules chỉ dùng `CurrentUser` và dependency kiểm tra role; thay demo auth bằng auth chuẩn mà không sửa nghiệp vụ.

## 7. Database transaction flow (ADR-010 — VERIFIED tại BE-03)

```mermaid
sequenceDiagram
    autonumber
    participant R as Router
    participant Dep as get_db_session
    participant S as Service
    participant P as Repository
    participant DB as PostgreSQL
    R->>Dep: Yêu cầu AsyncSession
    Dep-->>R: session - không tự commit
    R->>S: use_case(session, data)
    S->>DB: BEGIN - transaction tường minh do service mở
    S->>P: add / update / query
    P->>DB: flush khi cần
    alt Thành công
        S->>DB: COMMIT
        S-->>R: Kết quả
    else Lỗi
        S->>DB: ROLLBACK
        S-->>R: Raise AppException hoặc lỗi gốc
    end
    R->>Dep: Kết thúc request
    Dep->>DB: Đóng session, rollback nếu còn transaction dở
```

Quy tắc: repository không commit; dependency không commit; không `create_all()` khi startup; không chạy migration khi import hoặc khi khởi động. Pattern `async with session.begin()` với SQLAlchemy 2.1.10 đã kiểm chứng trên PostgreSQL thật tại BE-03 (commit, rollback, không auto-commit).

## 8. Image upload flow (IMPLEMENTED tại BE-07; ảnh đính kèm BE-08 — chi tiết DETECTION_WORKFLOW §3, §9.3)

Định hướng PO (D03, BE-03.1): upload ảnh bằng `multipart/form-data` (dependency `python-multipart` cần PO phê duyệt trong task tương ứng), ảnh lưu thật trong MinIO, bổ sung detection mode mới cho inference thật.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Router
    participant S as Service
    participant V as Image validation
    participant OS as Storage adapter
    participant P as Repository
    participant DB as PostgreSQL
    C->>R: multipart upload ảnh
    R->>R: Kiểm tra auth, role, giới hạn kích thước request
    R->>S: Bytes ảnh + metadata đã validate
    S->>V: Kiểm tra nội dung là ảnh thật, định dạng, kích thước pixel
    V-->>S: OK hoặc lỗi 413/415/422
    S->>S: Backend sinh object key - không dùng filename của user
    S->>OS: put_object private
    OS-->>S: OK
    S->>DB: BEGIN
    S->>P: Lưu metadata + object key
    alt Commit thành công
        S->>DB: COMMIT
        S-->>R: Metadata ảnh
    else Commit thất bại
        S->>DB: ROLLBACK
        S->>OS: Xóa object vừa ghi - best effort
        S->>S: Log cảnh báo kèm object key, không kèm nội dung ảnh
        S-->>R: Lỗi
    end
    R-->>C: Response
```

- Giới hạn: kích thước upload, kích thước pixel, định dạng cho phép — cấu hình tại BE-03 (`MAX_UPLOAD_SIZE_MB`, `MAX_IMAGE_WIDTH`, `MAX_IMAGE_HEIGHT`), áp dụng cho upload từ BE-07 (thêm: `Content-Length` bắt buộc, chặn 413 trước khi đọc body).
- Xử lý "ảnh lưu thành công nhưng DB thất bại": xóa object best-effort; object mồ côi còn sót (khi xóa cũng lỗi) được dọn bằng job đối soát — **DEFERRED**.
- Upload multipart và xử lý ảnh cần dependency chưa được phê duyệt (ví dụ `python-multipart`, thư viện xử lý ảnh) — xem "Known limitations".

## 9. YOLO inference flow (ADR-016 ACCEPTED; ADR-017 ACCEPTED tại BE-08 — engine VERIFIED tại BE-04, tích hợp application VERIFIED tại BE-07)

Engine đã triển khai: [docs/ai/INFERENCE_ENGINE.md](../ai/INFERENCE_ENGINE.md). Phần lifespan/Service trong sơ đồ dưới đã IMPLEMENTED ở BE-07 (chi tiết luồng: [DETECTION_WORKFLOW.md](../api/DETECTION_WORKFLOW.md)).

```mermaid
flowchart TD
    Input["Image input"] --> Validate["Image validation"]
    Validate --> Store["Image storage"]
    Store --> Infer["YOLO inference - thread riêng, có concurrency limit"]
    Infer --> Post["Detection post-processing"]
    Post --> Result["Detection result"]
    Result --> Business["Business processing - đếm rầy, ngưỡng, cảnh báo"]
    Business --> Persist["Persistence"]
    Infer -->|"lỗi hoặc timeout"| Fail["Lỗi rõ ràng - không tạo fake detections"]
```

```mermaid
sequenceDiagram
    autonumber
    participant L as App lifespan
    participant I as Inference service
    participant F as best.pt
    participant S as Service
    L->>I: startup - nếu inference được bật
    I->>F: Kiểm tra tồn tại + SHA-256 so với giá trị đã phê duyệt
    alt Checksum khớp
        I->>I: Load model một lần
    else Thiếu file hoặc sai checksum
        I-->>L: Đánh dấu inference unavailable - không download, không fallback
    end
    S->>I: detect(image)
    I->>I: Chờ slot concurrency
    I->>I: Chạy inference trong worker thread, có timeout
    I-->>S: Danh sách detection đã chuẩn hóa
```

Quy tắc:

- Model quản lý trong `src/infrastructure/inference/`; không load trong router; không load mỗi request.
- Inference blocking chạy ngoài event loop; có concurrency limit và timeout.
- Model path cố định từ settings; người dùng không được cung cấp model path.
- Thiếu checkpoint → inference unavailable (lỗi 503 cho các API cần inference); **không** tự download, **không** fallback sang pretrained model, **không** fake detections.
- `best.pt` chứa pickle: chỉ load khi SHA-256 khớp giá trị đã phê duyệt.
- Đã kiểm chứng tại BE-04: task `detect`, class `0: ray_chong_canh` (1 class), kiến trúc `yolo26n`, `imgsz=640`, `conf=0.25`, `iou=0.7`, `max_det=300`, CPU, output schema (pixel `x1,y1,x2,y2`). Load restricted `weights_only=True`, offline. Một worker thread, hàng đợi giới hạn (`INFERENCE_BUSY`), timeout tổng; inference đang chạy không bị ngắt.
- Theo quyết định PO (BE-04): model đã được validate/test trong giai đoạn training; backend **không** đánh giá lại accuracy và **không** benchmark latency/memory.

## 10. Storage integration (ADR-015 — ACCEPTED, VERIFIED tại BE-03 và BE-03.1)

- Adapter `src/infrastructure/storage/minio_storage.py` (`MinioStorage`); service phụ thuộc adapter, không phụ thuộc SDK. SDK đồng bộ chạy trong `ThreadPoolExecutor` riêng (`max_workers = MINIO_MAX_CONCURRENCY`) kèm `asyncio.Semaphore`; slot chỉ được nhả khi **thread** kết thúc (không phải khi coroutine bị cancel), nên số blocking SDK call đồng thời luôn ≤ `MINIO_MAX_CONCURRENCY` (BE-03.1, AUD-055). Cancellation/timeout của coroutine **không** dừng SDK call đang chạy; call đó kết thúc trong nền, giới hạn bởi urllib3 timeout. `close()` (lifespan shutdown) từ chối việc mới, hủy việc chưa bắt đầu, để việc đang chạy kết thúc. Timeout/retry cấu hình qua urllib3 (chỉ retry GET/HEAD).
- Streaming (`stream_object`): tiêu thụ bằng `contextlib.aclosing(...)`; khi đọc hết, dừng sớm, consumer lỗi, cancel hoặc SDK đọc lỗi, response được `close()` + `release_conn()` đúng một lần; nếu một lần đọc đang chạy trong thread thì việc đóng được hoãn tới khi lần đọc đó kết thúc (không đóng connection dưới chân thread).
- Bucket: `agriguard-originals` (ảnh bẫy gốc), `agriguard-detections` (ảnh kết quả), `agriguard-reports` (báo cáo). Adapter chỉ cho phép 3 bucket này.
- Database lưu metadata và object key; không lưu binary ảnh trong PostgreSQL. SHA-256 được tính khi upload và lưu thành object metadata.
- Bucket private (không có bucket policy cấp quyền); anonymous GET/PUT/LIST/DELETE bị từ chối (kiểm chứng thật).
- Bootstrap **non-destructive** (BE-03.1, AUD-054): (1) pre-flight chỉ đọc — bucket có sẵn mà policy có statement `Allow` → dừng **trước mọi thay đổi**, yêu cầu admin xử lý tường minh; (2) tạo bucket thiếu (private), an toàn khi chạy đồng thời; (3) chỉ tạo/cập nhật policy do nó quản lý `APP_POLICY_NAME` (`src/infrastructure/storage/bootstrap.py`, dạng `<app-user>-readwrite`); (4) tạo app user nếu chưa có — user có sẵn giữ nguyên secret; (5) kiểm tra app credentials truy cập được mọi bucket (sai secret → dừng, hướng dẫn rotation tường minh). Không bao giờ xóa/ghi đè bucket policy, xóa object/bucket. Exit code: 0 thành công, 1 lỗi storage/mạng, 2 từ chối.
- Credential separation: root credentials chỉ dùng cho `python -m src.infrastructure.storage.bootstrap`; ứng dụng dùng app user với policy giới hạn 3 bucket (đọc/ghi/xóa object, list; không tạo/xóa bucket, không admin).
- Object key do backend sinh: `<category>/<yyyy>/<mm>/<uuid4hex>.<ext>`; key được validate (không `..`, `//`, ký tự lạ).
- Presigned GET URL ngắn hạn (mặc định 3600 giây, tối đa `MINIO_PRESIGNED_URL_TTL_SECONDS`), ký bằng client riêng cho `MINIO_PUBLIC_ENDPOINT` (không thay host sau khi ký), sinh khi trả response, **không** lưu vào database.
- Môi trường public (BE-10) cần `MINIO_PUBLIC_ENDPOINT` HTTPS mà trình duyệt truy cập được; nếu không, dùng phương án backend proxy (`stream_object`).

## 11. Error handling

Chi tiết: [docs/api/RESPONSE_STANDARD.md](../api/RESPONSE_STANDARD.md).

- **Success:** trả trực tiếp typed schema (camelCase), không wrapper — frontend `httpClient` trả nguyên body. Xóa: 204.
- **Error:** giữ envelope cũ và bổ sung `detail` + `errors` mà frontend đọc:

```json
{
  "success": false,
  "detail": "<thông điệp an toàn>",
  "errors": {"<field>": "<thông điệp>"},
  "error": {"code": "<ErrorCode>", "message": "...", "details": [...], "request_id": "..."},
  "meta": {"request_id": "...", "timestamp": "<ISO-8601 UTC>"}
}
```

Kèm header `X-Request-ID` (được expose qua CORS).

| Thành phần | Trạng thái |
|---|---|
| Error body | VERIFIED (BE-03) |
| Success format | VERIFIED cho endpoint nền tảng (raw typed schema) |
| Pagination format | NOT_IMPLEMENTED — BE-05 chốt: không pagination trong demo (frontend lọc/phân trang phía client; `limit` cho detections/activities) |

Quy tắc: custom `AppException`; handler tập trung; error code ổn định; chi tiết nội bộ chỉ ghi vào log; không stack trace ra client. `SQLAlchemyError` → 503 `DATABASE_UNAVAILABLE` chỉ khi không kết nối được/timeout/pool cạn, còn lại 500; `IntegrityError` không mặc định 409. Storage: unavailable/timeout → 503 + `Retry-After`; object not found → 404; permission/bucket thiếu/cấu hình → 500. Giữ `WWW-Authenticate`, `Allow`, `Retry-After`.

## 12. Deployment topology (ADR-025 — ACCEPTED tại BE-03.1; local stack VERIFIED tại BE-03 và BE-03.1)

```mermaid
flowchart LR
    Browser["Trình duyệt"] -->|"HTTPS"| CF["Frontend - Cloudflare Workers"]
    Browser -->|"HTTPS /api/v1 - cần endpoint public"| Proxy["HTTPS endpoint - cơ chế chưa chốt"]
    subgraph Host["Demo host - Docker Compose"]
        Proxy --> BE["backend - uvicorn 1 worker"]
        BE --> PG[("postgres")]
        BE --> MinIO[("minio - private")]
        BE --> Vol["model volume - best.pt read-only"]
    end
```

- Frontend chạy trên HTTPS nên trình duyệt sẽ chặn gọi API qua HTTP (mixed content). Backend demo **phải** có endpoint HTTPS; cơ chế (reverse proxy, tunnel...) chốt tại BE-10. Hiện mọi port chỉ bind `127.0.0.1`.
- CORS chỉ cho phép origin frontend cụ thể; không dùng `*`.
- Migration chạy như bước tường minh, không tự chạy khi container khởi động ở môi trường demo.
- Một worker (do in-memory session và model in-process).

## 13. Security boundaries

| Ranh giới | Quy tắc |
|---|---|
| Trình duyệt ↔ Backend | HTTPS; CORS allowlist; Bearer token opaque; authorization kiểm tra ở backend (frontend ẩn nút không phải authorization) |
| Backend ↔ PostgreSQL | Credentials từ environment; không log URL có mật khẩu |
| Backend ↔ Object storage | Bucket private; credentials từ environment; object key do backend sinh; presigned URL ngắn hạn |
| Backend ↔ Model file | Path cố định từ settings; kiểm tra SHA-256 trước khi load pickle; read-only |
| Logs | Không secrets, mật khẩu, token, Authorization header, toàn bộ request body |
| Demo data | Không dữ liệu cá nhân thật, không credentials thật trong bản demo công khai |

## 14. Deferred components

| Thành phần | Lý do hoãn | Khi nào quyết định |
|---|---|---|
| Business modules | Contract đã thiết kế tại BE-05 | IMPLEMENTED BE-06/07/08 |
| Tài khoản demo (cấu hình) và ma trận quyền | Đề xuất tại BE-05 | IMPLEMENTED BE-06; quyền cài đặt chốt tại BE-08 (D02) |
| Đối soát object mồ côi (process chết giữa lưu object và commit) | Bồi hoàn trong request đã có (BE-07); chỉ còn trường hợp process chết | DEFERRED (sau BE-07, khi PO yêu cầu) |
| Alert engine, thông báo | D09 (BE-07) | IMPLEMENTED BE-08 |
| Đối soát cảnh báo cho detection `VERIFIED` có trước alert engine | D08 BE-08: không tự sinh cảnh báo lịch sử | DEFERRED (lệnh tường minh, dry-run, khi PO yêu cầu) |
| Đồng bộ cấu hình/lịch chụp xuống ESP32, telemetry thiết bị | Không có thiết bị/gateway (OD-04, D02) | DEFERRED |
| Báo cáo PDF/XLSX phía backend | D07: CSV đủ cho định dạng frontend hỗ trợ; không dependency mới | DEFERRED |
| HTTPS public cho backend và MinIO | Chưa triển khai public | BE-10 |
| Production authentication, password hashing | ADR-013 DEFERRED | Sau giai đoạn demo |

## 15. Known limitations

- Restart backend làm mất toàn bộ demo sessions (khi có); chỉ chạy một worker; không scale ngang.
- PostgreSQL và MinIO không có transaction chung: ảnh đính kèm/tệp báo cáo dùng bồi hoàn (xóa object khi DB lỗi, log key); process chết giữa hai bước có thể để lại object mồ côi (đối soát DEFERRED).
- Ngưỡng cảnh báo 3 mức (NORMAL/WATCH/CRITICAL), DEMO_DEFAULT 0/5/7 (trước 27/12/2026: 4 mức 0/3/5/7), chưa được chuyên gia xác nhận.
- Inference in-process chia sẻ CPU/RAM với API; latency/memory không đo (ngoài phạm vi theo quyết định PO).
- Backend không có số liệu accuracy riêng (PO: model đã validate trong giai đoạn training).
- `python-multipart` đã được PO phê duyệt và cài ở BE-07 (D06). Mỗi dependency mới cần PO phê duyệt trong task tương ứng.
- Ultralytics khi import thay `PIL.Image.open`, `torch.save` toàn process và đặt `OMP_NUM_THREADS=1`; kéo theo transitive `httpx2` (PO chấp nhận như transitive tại review BE-04, D01). License Ultralytics chưa được PO xác nhận.
- Container image có torch/ultralytics (CPU) nhưng không chứa checkpoint; BE-07: backend mount `./models:/app/models:ro`, runtime có thư viện hệ thống cho OpenCV — inference trong container VERIFIED (test Docker). HTTPS public: BE-10.
- Inference tuần tự (`AI_MAX_CONCURRENCY=1`, hàng đợi `AI_MAX_PENDING_REQUESTS`); ảnh đi qua backend (proxy) — phù hợp demo một worker, không scale ngang.
- Không pagination server-side trong demo (BE-05).
- Trình duyệt đọc ảnh qua proxy backend (OD-10/D03), không dùng presigned URL; demo public cần `PUBLIC_BASE_URL` HTTPS (bắt buộc khi `APP_ENV=production`) — BE-10.
- Frontend có các kỳ vọng vượt phạm vi demo auth hiện tại (refresh token, users CRUD, đổi/quên mật khẩu). PO đã định hướng tại BE-03.1 (D03): không hỗ trợ các tính năng này trong demo; BE-05 phân loại REMOVE_FROM_DEMO/ADAPT trong [FRONTEND_BACKEND_MAPPING.md](../api/FRONTEND_BACKEND_MAPPING.md).
- Cancellation/timeout không dừng một MinIO SDK call đang chạy (giới hạn của SDK đồng bộ); call đó vẫn chiếm slot concurrency tới khi kết thúc hoặc chạm urllib3 timeout.
