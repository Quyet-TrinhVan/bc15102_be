# AgriGuard AI — Backend (`bc15102_be`)

Backend FastAPI cho AgriGuard AI: giám sát rầy chổng cánh trên cây có múi qua trạm bẫy dính thông minh, camera và AI object detection.

> Trạng thái: **BE-08 — Business Modules** (IN_REVIEW, chờ PO review; BE-00…BE-07 đã hoàn thành).
> Đã có: PostgreSQL + Alembic (business schema, head `7c3e91d2a4b6`), MinIO, health/readiness, Demo Authentication và master data (BE-06), YOLO inference thật trong API (upload multipart hoặc ảnh mẫu → kết quả nháp → xác minh/hiệu chỉnh/loại bỏ/bỏ nháp), ảnh qua proxy token ký ngắn hạn, monitoring tính từ kết quả đã xác minh (BE-07); alert engine + quản lý cảnh báo, nhật ký, bảo trì, ảnh đính kèm, báo cáo CSV, cài đặt/ngưỡng, thông báo (BE-08); Docker Compose, test thật.
> **Chưa có:** frontend vẫn chạy mock (tích hợp ở BE-09 — [FRONTEND_INTEGRATION_CHECKLIST.md](docs/api/FRONTEND_INTEGRATION_CHECKLIST.md)); đồng bộ thiết bị vật lý (DEFERRED); triển khai public (BE-10). Lệnh trong README đều đã chạy thử, trừ chỗ ghi **NOT_VERIFIED**.

## 1. Tech stack

Python 3.12 · uv · FastAPI · Uvicorn (1 worker) · Pydantic Settings v2 · SQLAlchemy 2 async + asyncpg · Alembic · PostgreSQL 16 · MinIO (SDK `minio`) · Ultralytics YOLO 8.4.182 + PyTorch CPU (BE-04) · Loguru · Ruff · Mypy strict · Pytest · Docker Compose.

Quy tắc phát triển bắt buộc: [AGENTS.md](AGENTS.md). Kiến trúc: [docs/architecture/](docs/architecture/). Chuẩn response: [docs/api/RESPONSE_STANDARD.md](docs/api/RESPONSE_STANDARD.md).

## 2. Yêu cầu

- [uv](https://docs.astral.sh/uv/) (đã kiểm chứng với 0.11.7) — tự cài Python 3.12 theo `.python-version`.
- Docker + Docker Compose v2 (đã kiểm chứng: Docker 29.4.0, Compose 5.1.2).
- Port trống trên `127.0.0.1`: `8000` (backend), `5442` (PostgreSQL), `9010` (MinIO API), `9011` (MinIO console). Đổi được trong `.env`.

## 3. Cấu trúc thư mục

```
configs/      settings, database, responses, exceptions, logging
alembic/      migration environment + versions/
src/          main.py, api/, core/, db/, infrastructure/storage/, infrastructure/inference/,
              modules/ (auth, users, farms, plots, stations, detections, monitoring, images,
              settings, notifications, attachments, alerts, journals, maintenance, reports)
scripts/      seed_demo.py, import_sample_images.py, model_validation/validate_inference.py
backups/      dump database local (git-ignored, quyền 700/600; không commit)
tests/        unit/, integration/, e2e/
models/       yolo/v3/best.pt (git-ignored)
datasets/     test/images/ (git-ignored, ảnh test local)
artifacts/    output sinh ra (git-ignored)
docker/       backend-entrypoint.sh
Dockerfile, compose.yaml, .env.example
```

## 4. Cấu hình

```bash
cp .env.example .env
# Sửa ít nhất: DB_PASSWORD, MINIO_SECRET_KEY, MINIO_ROOT_PASSWORD (giá trị mạnh, khác nhau)
# Demo login: DEMO_AUTH_ENABLED=true và DEMO_{ADMIN,FARMER,TECHNICIAN}_PASSWORD (mục 7a)
```

- `.env` không bao giờ được commit (đã nằm trong `.gitignore`).
- `.env.example` mô tả 4 profile: local host, Docker Compose, test, public demo.
- `MINIO_ACCESS_KEY`/`MINIO_SECRET_KEY` là **app user** do bootstrap tạo; `MINIO_ROOT_*` chỉ dùng cho container MinIO và bootstrap.
- AI (BE-07): `AI_ENABLED=true` nạp model một lần khi khởi động (`AI_MODEL_PATH`, SHA-256 phải khớp `AI_MODEL_SHA256`); model không sẵn sàng → app vẫn chạy, readiness `ai: down`, analyze trả 503. `AI_ENABLED=false` → analyze trả `503 AI_DISABLED`.
- Ảnh (BE-07): `PUBLIC_BASE_URL` (URL công khai của backend, dùng để tạo link ảnh; `https` bắt buộc khi `APP_ENV=production`), `IMAGE_URL_SECRET` (bắt buộc khi bật demo auth: ≥ 32 ký tự ngẫu nhiên, khác mọi mật khẩu khác — tạo bằng `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`), `IMAGE_URL_TTL_SECONDS` (mặc định 900).
- Demo Authentication (BE-06): `DEMO_AUTH_ENABLED=true` yêu cầu đủ 3 mật khẩu `DEMO_*_PASSWORD` (không phải placeholder `change_me…`, ≥ 8 ký tự, ≥ 12 khi `APP_ENV=demo`, khác nhau). `APP_ENV=production` + `DEMO_AUTH_ENABLED=true` bị từ chối. Mật khẩu chỉ đặt trong `.env`; **không** dùng mật khẩu ghi trong frontend.
- Cấu hình sai → ứng dụng dừng ngay với thông báo tên field, không in giá trị.
- `API_DOCS_ENABLED`: để trống = `/docs`, `/redoc`, `/openapi.json` bật ở `development`/`test`, tắt ở `production`; `true`/`false` để ghi đè.

## 5. Chạy toàn bộ bằng Docker Compose

```bash
docker compose up -d --wait postgres minio
docker compose --profile bootstrap run --rm storage-bootstrap   # một lần, idempotent
docker compose run --rm backend alembic upgrade head            # migration tường minh
docker compose up -d --build --wait backend
curl http://127.0.0.1:8000/health/ready
```

- Bootstrap (**non-destructive**): tạo bucket còn thiếu ở dạng private, policy giới hạn `agriguard-app-readwrite` và app user; chạy lại không thay đổi gì.
  - Bucket có sẵn mà có bucket policy cấp quyền (ví dụ public read) → bootstrap **dừng trước mọi thay đổi** (exit code 2) và báo tên bucket. Bootstrap không tự xóa policy: admin phải kiểm tra và gỡ policy đó một cách tường minh rồi chạy lại.
  - App user đã tồn tại → giữ nguyên secret (không tự đổi mật khẩu). Nếu `MINIO_SECRET_KEY` trong `.env` không khớp, bootstrap dừng (exit code 2) — xem mục *Rotation credentials*.
  - Không bao giờ xóa object, bucket hay policy ngoài phạm vi dự án.
- Container backend không tự chạy migration hay bootstrap.
- Xem log: `docker compose logs -f backend`.

## 6. Chạy backend trên host (hạ tầng trong Docker)

```bash
uv sync --locked --group dev
docker compose up -d --wait postgres minio
uv run python -m src.infrastructure.storage.bootstrap
uv run alembic upgrade head
uv run uvicorn src.main:app --host 127.0.0.1 --port 8000
```

Dùng `.env` với `DB_HOST=localhost`, `DB_PORT=5442`, `MINIO_ENDPOINT=localhost:9010` (mặc định của `.env.example`). Nếu backend container đang chiếm port 8000, chạy host mode ở port khác (`--port 8010`).

## 7. Endpoints hiện có

| Method | Path | Mô tả |
|---|---|---|
| GET | `/health/live` | Process còn sống (200) |
| GET | `/health/ready` | PostgreSQL + MinIO + bucket: 200 hoặc 503 |
| GET | `/api/v1/info` | Tên, version, môi trường, timezone, giờ server, trạng thái tính năng |
| GET | `/docs`, `/redoc`, `/openapi.json` | Tài liệu OpenAPI (tắt mặc định khi `APP_ENV=production`) |
| POST · GET · POST | `/api/v1/auth/login` · `/auth/me` · `/auth/logout` | Demo Authentication (BE-06) |
| GET | `/api/v1/users`, `/users/{id}`, `/roles` | Tài khoản demo và vai trò (chỉ đọc) |
| GET | `/api/v1/regions` | Vùng trồng |
| GET · POST · GET/PUT/DELETE · PATCH | `/api/v1/farms`, `/farms/{id}`, `/farms/{id}/image` | Vườn |
| GET · POST · GET/PUT/DELETE | `/api/v1/plots`, `/plots/{id}` | Lô |
| GET · POST · GET/PUT/DELETE | `/api/v1/stations`, `/stations/{id}` | Trạm (snapshot) |
| GET/PUT | `/api/v1/stations/{id}/configuration` | Cấu hình thiết bị (mong muốn) |
| GET · POST | `/api/v1/stations/{id}/trap-sessions` | Danh sách phiên bẫy · thay tấm bẫy |
| POST | `/api/v1/trap-sessions/{id}/close` | Đóng phiên bẫy |
| GET | `/api/v1/detections/samples` | 10 ảnh mẫu thật (BE-07) |
| POST | `/api/v1/detections/analyze` | Upload ảnh (multipart) hoặc chọn ảnh mẫu → YOLO thật → kết quả nháp |
| POST · DELETE | `/api/v1/detections/{id}/confirm` · `/detections/{id}` | Xác minh/hiệu chỉnh/loại bỏ · bỏ nháp |
| GET | `/api/v1/detections`, `/detections/{id}`, `/stations/{id}/images` | Kết quả nhận diện, ảnh của trạm |
| GET | `/api/v1/monitoring/summary`, `/trend`, `/records`, `/stats`, `/plots`, `/api/v1/activities` | Giám sát (tính từ kết quả đã xác minh) |
| GET | `/api/v1/images/{token}` | Ảnh gốc/annotated/đính kèm qua token ký ngắn hạn (không cần header) |
| GET · POST · DELETE | `/api/v1/stations/{id}/maintenance` · `/maintenance/{id}` | Bảo trì trạm (BE-08) |
| GET | `/api/v1/alerts`, `/alerts/counts`, `/alerts/{id}` | Cảnh báo (BE-08) |
| POST | `/api/v1/alerts/{id}/acknowledge`, `/assign`, `/status`, `/notes`, `/attachments` | Xử lý cảnh báo; đính kèm ảnh (multipart) |
| GET · POST · GET/PUT/DELETE | `/api/v1/journals`, `/journals/{id}` | Nhật ký canh tác (BE-08) |
| POST · DELETE | `/api/v1/journals/{id}/attachments` · `/journals/{id}/attachments/{attachmentId}` | Ảnh nhật ký (multipart) |
| GET · POST · POST · GET/DELETE · GET | `/api/v1/reports`, `/reports/preview`, `/reports/{id}`, `/reports/{id}/download` | Báo cáo (CSV lưu MinIO, BE-08) |
| GET · PUT | `/api/v1/settings`, `/settings/thresholds`, `/settings/notifications`, `/settings/schedule` | Cài đặt (sửa: chỉ ADMIN) |
| GET · POST | `/api/v1/notifications`, `/notifications/unread-count`, `/notifications/{id}/read`, `/notifications/read-all` | Thông báo (đã đọc theo tài khoản) |

Mọi endpoint `/api/v1` trừ `/info` và `/auth/login` cần `Authorization: Bearer <accessToken>`; quyền
theo vai trò: [API_SPECIFICATION.md §3](docs/api/API_SPECIFICATION.md).

## 7a. Demo login và dữ liệu demo (BE-06)

Seed dữ liệu demo (vùng Cao Phong, 1 vườn, 2 lô, 2 trạm `OFFLINE`/chưa đồng bộ, cấu hình, phiên bẫy
đang hoạt động, cài đặt, ngưỡng DEMO_DEFAULT 3 mức 0/5/7). Lệnh **tường minh**, idempotent, một
transaction, chỉ thêm bản ghi còn thiếu (không ghi đè chỉnh sửa, không xóa), từ chối
`APP_ENV=production`; không tạo detection, cảnh báo, ảnh hay telemetry giả. Chạy từ host (image
backend không chứa `scripts/`) sau migration:

```bash
uv run python -m scripts.seed_demo                         # development (.env)
uv run --env-file .env.test python -m scripts.seed_demo    # test DB
```

Kết quả in bảng `table / before / created / after` và đích `host:port/db` (không in credentials).

Đăng nhập qua Swagger (`http://127.0.0.1:8000/docs`): mở `POST /api/v1/auth/login` → *Try it out* →
`{"identifier": "admin", "password": "<DEMO_ADMIN_PASSWORD trong .env>", "remember": false}` → copy
`accessToken` → nút **Authorize** (DemoBearer) → dán token. Identifier là username
(`admin`/`farmer`/`technician`) hoặc email `DEMO_*_EMAIL`. Session nằm trong bộ nhớ: restart backend
thì đăng nhập lại.

Bằng `curl` (đọc mật khẩu từ `.env`, không in ra màn hình):

```bash
DEMO_PW="$(grep '^DEMO_ADMIN_PASSWORD=' .env | cut -d= -f2-)"
TOKEN="$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"identifier\":\"admin\",\"password\":\"$DEMO_PW\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["accessToken"])')"
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/farms
curl -s -X POST -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/auth/logout
unset DEMO_PW TOKEN
```

Ví dụ CRUD và phiên bẫy (với `TOKEN` của ADMIN như trên; `H="Authorization: Bearer $TOKEN"`; id là
chuỗi số lấy từ response trước):

```bash
H="Authorization: Bearer $TOKEN"; API=http://127.0.0.1:8000/api/v1
curl -s -H "$H" $API/regions                                   # vùng từ PostgreSQL
curl -s -H "$H" -H 'Content-Type: application/json' -X POST $API/farms \
  -d '{"code":"FARM-TEST-01","name":"Vườn thử","areaHa":1.5,"lat":20.70,"lng":105.33}'
curl -s -H "$H" -H 'Content-Type: application/json' -X POST $API/plots \
  -d '{"farmId":"<farmId>","code":"LO-1","name":"Lô 1","areaHa":0.5,"plantingYear":2020}'
curl -s -H "$H" -H 'Content-Type: application/json' -X POST $API/stations \
  -d '{"code":"TS-01","name":"Trạm thử","farmId":"<farmId>","plotId":"<plotId>","deviceStatus":"OFFLINE","lat":20.70,"lng":105.33}'
curl -s -H "$H" "$API/stations?farmId=<farmId>"                  # snapshot + phiên ACTIVE
curl -s -H "$H" -H 'Content-Type: application/json' -X PUT $API/stations/<stationId>/configuration \
  -d '{"captureTimes":["07:00","17:00"],"captureFrequency":"TWICE_DAILY","flashEnabled":true}'
```

Quy trình phiên bẫy (quyền `station:write`: ADMIN, TECHNICIAN): mỗi trạm có tối đa một phiên
`ACTIVE` (trạm mới tự có phiên đầu tiên). **Thay tấm bẫy** = `POST /stations/{id}/trap-sessions`
(body tùy chọn `{"startedAt": "<ISO có offset>", "trapType": "...", "note": "..."}`): phiên đang mở
được đóng đúng tại `startedAt` và phiên mới bắt đầu. **Gỡ bẫy không thay** =
`POST /trap-sessions/{id}/close` (body tùy chọn `{"endedAt": ..., "note": ...}`). Thời điểm không
được ở tương lai, không chồng lấn phiên trước; xem `GET /stations/{id}/trap-sessions`.

```bash
curl -s -H "$H" -X POST $API/stations/<stationId>/trap-sessions
curl -s -H "$H" $API/stations/<stationId>/trap-sessions
curl -s -H "$H" -X POST $API/trap-sessions/<sessionId>/close
```

## 7b. AI detection và monitoring (BE-07)

1. Bật AI trong `.env`: `AI_ENABLED=true` (model tại `models/yolo/v3/best.pt`, không sửa/không di chuyển).
2. Nhập 10 ảnh mẫu thật từ `datasets/test/images` vào MinIO (tường minh, idempotent, không ghi đè, từ chối `APP_ENV=production`; chạy từ host):

```bash
uv run python -m scripts.import_sample_images                         # development (.env)
uv run --env-file .env.test python -m scripts.import_sample_images    # test stack
```

   In `files / uploaded / already_present / invalid / catalog_size`. Lần đầu có các dòng `WARNING … NoSuchKey` (kiểm tra object chưa tồn tại) — bình thường.

3. Khởi động backend (mục 6), đăng nhập lấy `TOKEN` (mục 7a), rồi:

```bash
H="Authorization: Bearer $TOKEN"; API=http://127.0.0.1:8000/api/v1
curl -s -H "$H" $API/detections/samples | python3 -m json.tool | head -20     # key = sampleId
# Upload ảnh local (multipart; JPEG/PNG). Có thể thêm -F capturedAt=<ISO 8601 có múi giờ>:
# thời điểm này phải nằm trong một phiên bẫy của trạm (không có -> dùng giờ nhận ảnh)
curl -s -H "$H" -F stationId=1 \
  -F "file=@datasets/test/images/V1 B01 20260906 02.jpg;type=image/jpeg" $API/detections/analyze > /tmp/analyze.json
# Hoặc phân tích một ảnh mẫu (không gửi file)
curl -s -H "$H" -F stationId=1 -F sampleId=<key> $API/detections/analyze
# Xác minh nguyên kết quả model (VERIFIED)
python3 -c 'import json; r=json.load(open("/tmp/analyze.json")); d=r["detection"]; print(json.dumps({"imageId": r["image"]["id"], "detectionId": d["id"], "boxes": d["boxes"], "verification": "VERIFIED", "note": ""}))' > /tmp/confirm.json
DET=$(python3 -c 'import json; print(json.load(open("/tmp/analyze.json"))["detection"]["id"])')
curl -s -H "$H" -H 'Content-Type: application/json' -d @/tmp/confirm.json $API/detections/$DET/confirm
curl -s -H "$H" $API/detections/$DET                       # chi tiết; imageRef / annotatedImageRef
curl -s -o original.jpg "$(python3 -c 'import json; print(json.load(open("/tmp/analyze.json"))["image"]["imageRef"])')"
curl -s -H "$H" $API/monitoring/summary; curl -s -H "$H" $API/monitoring/records
curl -s -X DELETE -H "$H" $API/detections/<id-nháp>       # bỏ kết quả nháp (chỉ PENDING)
```

- Link ảnh (`imageRef`, `annotatedImageRef`) mở trực tiếp trong trình duyệt, hết hạn sau `IMAGE_URL_TTL_SECONDS`; lấy lại bằng cách gọi lại API. MinIO không được expose.
- Hiệu chỉnh: đặt `"rejected": true` cho box model sai và/hoặc thêm box thủ công `{"x","y","w","h"` (tỉ lệ 0..1), `"confidence": null}` rồi gửi `"verification": "ADJUSTED"`. Loại bỏ cả ảnh: `"REJECTED"`.
- Monitoring chỉ tính kết quả `VERIFIED`/`ADJUSTED`; bản nháp `PENDING` đếm riêng; trạm chưa có quan sát hiển thị "không có dữ liệu" (khác 0). Ngữ nghĩa: [DETECTION_WORKFLOW.md §8](docs/api/DETECTION_WORKFLOW.md).
- Docker: `AI_ENABLED=true docker compose up -d --wait backend` (model mount read-only `./models:/app/models:ro`; image không chứa model). Ảnh mẫu và seed chạy từ host.

## 7c. Cảnh báo, nhật ký, bảo trì, báo cáo, cài đặt, thông báo (BE-08)

Cảnh báo **chỉ** phát sinh khi xác nhận (`VERIFIED`/`ADJUSTED`) một kết quả có số rầy đạt ngưỡng
`WATCH` trở lên (mục 7b) — ngưỡng đọc từ `GET /settings` (3 mức NORMAL/WATCH/CRITICAL, DEMO_DEFAULT
0/5/7, chưa được chuyên gia
xác nhận). Response xác nhận có `alert`; mỗi trạm tối đa một cảnh báo mở, mức tăng cập nhật cảnh báo
đang mở, không tự đóng. Quy tắc: [DETECTION_WORKFLOW.md §9](docs/api/DETECTION_WORKFLOW.md).

```bash
H="Authorization: Bearer $TOKEN"; API=http://127.0.0.1:8000/api/v1; J='Content-Type: application/json'
curl -s -H "$H" $API/settings                                   # ngưỡng, tùy chọn thông báo, lịch chụp chung
curl -s -H "$H" "$API/alerts?status=OPEN"; curl -s -H "$H" $API/alerts/counts
curl -s -H "$H" $API/alerts/<alertId>                           # bằng chứng, ảnh ký ngắn hạn, diễn biến
curl -s -X POST -H "$H" $API/alerts/<alertId>/acknowledge
curl -s -X POST -H "$H" -H "$J" -d '{"userId":"usr_technician"}' $API/alerts/<alertId>/assign   # ADMIN/TECHNICIAN
curl -s -X POST -H "$H" -H "$J" -d '{"note":"Kiểm tra lộc non quanh trạm"}' $API/alerts/<alertId>/notes
curl -s -X POST -H "$H" -F "file=@<ảnh>.jpg;type=image/jpeg" $API/alerts/<alertId>/attachments
curl -s -X POST -H "$H" -H "$J" -d '{"status":"RESOLVED","note":"Đã kiểm tra thực địa"}' $API/alerts/<alertId>/status
curl -s -H "$H" $API/notifications; curl -s -H "$H" $API/notifications/unread-count
curl -s -X POST -H "$H" $API/notifications/read-all              # chỉ tài khoản đang đăng nhập
# Nhật ký (ảnh gửi riêng bằng multipart; "attachments" luôn [])
curl -s -X POST -H "$H" -H "$J" -d '{"title":"Kiểm tra lộc non","type":"PEST_INSPECTION","farmId":"<farmId>","stationId":"<stationId>","performedAt":"2026-12-19T08:00:00+07:00","performedBy":"Nông dân","content":"","alertId":"<alertId>","outcome":"COMPLETED","resultNote":"","attachments":[]}' $API/journals
curl -s -X POST -H "$H" -F "file=@<ảnh>.jpg;type=image/jpeg" $API/journals/<journalId>/attachments
# Bảo trì trạm (TECHNICIAN/ADMIN; không đổi trạng thái/pin/đồng bộ của trạm)
curl -s -X POST -H "$H" -H "$J" -d '{"type":"INSPECTION","title":"Kiểm tra trạm","description":"","performedAt":"2026-12-19T08:00:00+07:00","performedBy":"Kỹ thuật viên","result":"OK"}' $API/stations/<stationId>/maintenance
# Báo cáo: xem trước (không lưu) · tạo (lưu CSV vào MinIO) · tải CSV đã lưu
curl -s -X POST -H "$H" -H "$J" -d '{"type":"OVERVIEW","from":"2026-12-01","to":"2026-12-19"}' $API/reports/preview
curl -s -X POST -H "$H" -H "$J" -d '{"type":"OVERVIEW","from":"2026-12-01","to":"2026-12-19"}' $API/reports
curl -s -H "$H" -o bao-cao.csv $API/reports/<reportId>/download
```

- Quyền: chỉ ADMIN sửa `/settings/*` (ngưỡng, tùy chọn thông báo, lịch chung); TECHNICIAN sửa cấu hình/lịch chụp của trạm (`PUT /stations/{id}/configuration`) và bảo trì; FARMER không giao việc cảnh báo, không ghi bảo trì. Ma trận: [API_SPECIFICATION.md §3](docs/api/API_SPECIFICATION.md).
- Tệp báo cáo: CSV UTF-8 (có BOM, mở được bằng Excel), gồm phạm vi, kỳ, thời điểm tạo, số liệu, cách tính và lưu ý DEMO_DEFAULT; lưu ở bucket báo cáo (private), chỉ tải được khi đăng nhập.
- Ảnh đính kèm: JPEG/PNG (kiểm tra nội dung), tối đa 6 ảnh mỗi cảnh báo/nhật ký; link ảnh hết hạn sau `IMAGE_URL_TTL_SECONDS`.
- Hai detection `VERIFIED` tạo ở BE-07 trên development không có cảnh báo (trước alert engine) và không được tự đối soát (D08).

## 8. Database và migration

- Schema chỉ thay đổi qua Alembic; ứng dụng không `create_all()` và không tự migrate.
- `uv run alembic upgrade head` · `uv run alembic current` · `uv run alembic upgrade head --sql` (offline, chỉ in SQL) · `uv run alembic check`.
- Revision mới: `uv run alembic revision -m "..."` (tự chạy Ruff trên file sinh ra).
- Revisions: `b78b5f088d47` (baseline rỗng) → `409f024fc5ef` (business schema, BE-05, 19 bảng) → `7c3e91d2a4b6` (BE-06, OD-09/OD-12: `notification_reads`, ảnh trùng theo phiên bẫy; 20 bảng). Thiết kế: [DATABASE_DESIGN.md](docs/architecture/DATABASE_DESIGN.md), [DATA_DICTIONARY.md](docs/architecture/DATA_DICTIONARY.md).
- Development database đã ở head `7c3e91d2a4b6` (BE-06, OD-14, sau backup). Không downgrade development database: downgrade xóa bảng nghiệp vụ.
- Kiểm tra trên test DB: `uv run --env-file .env.test alembic upgrade head` · `... alembic current` · `... alembic check`.
- Transaction tường minh trong service: `async with session.begin(): ...`.

## 9. Object storage (MinIO)

- Bucket: `agriguard-originals`, `agriguard-detections`, `agriguard-reports` — private.
- Ảnh được đọc qua presigned URL ngắn hạn ký cho `MINIO_PUBLIC_ENDPOINT` (mặc định `localhost:9010`).
- MinIO console: http://127.0.0.1:9011 (đăng nhập bằng root credentials trong `.env`).
- `/health/ready` chỉ trả `bucketsRequired`/`bucketsAvailable`, không trả tên bucket; tên bucket thiếu nằm trong server log.
- Adapter giới hạn số thao tác MinIO đồng thời bằng `MINIO_MAX_CONCURRENCY`. Hủy (cancel) hoặc timeout một request **không** dừng thao tác MinIO đang chạy; thao tác đó kết thúc trong nền và vẫn chiếm slot.

## 10. Logging

- Loguru, một sink stdout; mỗi dòng có request ID; access log một dòng/request (health ở mức DEBUG).
- `LOG_LEVEL`, `LOG_COLORIZE` (host), `LOG_JSON=true` cho JSON lines. Container luôn tắt màu.
- Không log mật khẩu, token, header Authorization, request body.

## 10a. AI inference — script kiểm thử engine (BE-04)

Chi tiết: [docs/ai/INFERENCE_ENGINE.md](docs/ai/INFERENCE_ENGINE.md). Model `models/yolo/v3/best.pt` (`yolo26n`, class `0: ray_chong_canh`) chỉ được load khi SHA-256 khớp giá trị đã phê duyệt, ở chế độ offline và restricted `weights_only`.

```bash
# Toàn bộ thư mục ảnh (JPEG/PNG)
uv run python -m scripts.model_validation.validate_inference --input datasets/test/images --output artifacts/be04
# Một ảnh
uv run python -m scripts.model_validation.validate_inference --input "datasets/test/images/V1 B01 20260906 01.jpg" --output artifacts/be04_single
ls artifacts/be04/annotated_images              # ảnh kết quả (mở bằng trình xem ảnh bất kỳ)
```

Kết quả: `artifacts/be04/inference_results.json`, `inference_results.csv`, `annotated_images/`. Đây là kiểm thử chức năng; **không** phải đánh giá accuracy hay benchmark (model đã được validate trong giai đoạn training — quyết định PO).

## 11. Tests

```bash
uv sync --locked --group dev
uv run pytest                       # unit + mocked (không cần hạ tầng)
```

Test với hạ tầng thật dùng stack cô lập: compose project `agriguard-test` và file `.env.test` (git-ignored). Tạo `.env.test` từ `.env.example` và đặt **đầy đủ** mọi biến (không có fallback), với:

- `APP_ENV=test`; `DB_HOST=localhost`, `MINIO_ENDPOINT=localhost:<MINIO_API_HOST_PORT>`, `MINIO_PUBLIC_ENDPOINT=localhost:<MINIO_API_HOST_PORT>`;
- port riêng: `POSTGRES_HOST_PORT=25432` (= `DB_PORT`), `MINIO_API_HOST_PORT=29000`, `MINIO_CONSOLE_HOST_PORT=29001`, `BACKEND_HOST_PORT=18000`;
- tên riêng có chữ `test`: `DB_NAME`, `DB_USER`, `MINIO_ACCESS_KEY`, `MINIO_ROOT_USER`, bucket `agriguard-test-originals|detections|reports`;
- mọi password/secret khác `.env` development.

Lệnh đầy đủ (đã chạy thử ở BE-03.1):

```bash
uv sync --locked --group dev
docker compose -p agriguard-test --env-file .env.test up -d --wait postgres minio
uv run --env-file .env.test python -m src.infrastructure.storage.bootstrap
uv run --env-file .env.test alembic upgrade head
uv run pytest -m "" --cov=src --cov=configs --cov-report=term-missing   # tất cả
docker compose -p agriguard-test --env-file .env.test down               # dừng, giữ volume test
```

Chạy riêng từng nhóm: `uv run pytest -m real_postgresql` · `-m real_minio` · `-m real_http` · `-m docker_integration` · `-m real_model` (model thật + `datasets/test/images`; test detection BE-07 cần thêm PostgreSQL/MinIO của stack). Test BE-07: `tests/integration/test_detection_api_mocked.py`, `test_detection_api_real.py` (model thật), `test_detection_faults_real.py` (tiêm lỗi), `tests/e2e/test_detection_http_real.py` (uvicorn thật), `tests/e2e/test_docker_stack.py` (container có AI). Test BE-08: `tests/unit/test_business_units.py`, `tests/integration/test_business_api_real.py` (PostgreSQL + MinIO thật, detector giả để điều khiển số đếm; gồm đồng thời và tiêm lỗi), `tests/e2e/test_business_http_real.py` (uvicorn + model thật, luồng nghiệp vụ đầy đủ); `test_docker_stack.py` kiểm tra thêm cài đặt/cảnh báo/thông báo/báo cáo trong container.

Lưu ý: lần build image đầu tiên sau BE-04 tải PyTorch CPU (image ~2.1 GB) và có thể vượt timeout 600s của test Docker; khi đó build trước bằng `docker compose -p agriguard-test --env-file .env.test build backend` rồi chạy lại.

- `pytest` **không** cần `--env-file`: test thật tự đọc `.env.test` (hoặc file chỉ định bằng `AGRIGUARD_TEST_ENV_FILE=/đường/dẫn`) và **không** dùng biến môi trường của shell hay `.env` development. `--env-file` của `docker compose` chỉ dùng cho interpolation của compose, không truyền biến vào `uv`/`pytest`.
- Trước khi chạy, guard kiểm tra file test: thiếu biến, `APP_ENV` khác `test`, host không phải localhost, port khác compose test, tên DB/user/bucket không chứa `test`, hoặc giá trị trùng `.env` development → test **FAIL** ngay, không chạm dịch vụ nào.
- Uvicorn và Docker Compose do test khởi chạy chỉ nhận biến từ file test (Compose ưu tiên biến môi trường của shell hơn `--env-file`, nên test không kế thừa môi trường shell).
- Test thật **fail** (không skip) khi thiếu hạ tầng. Test bootstrap dùng bucket/user/policy riêng `agriguard-test-bs-*` và dọn sạch sau khi chạy.

## 12. Quality gates

```bash
uv lock --check
uv sync --locked --group dev --check
uv pip check
uv run ruff check --no-cache .
uv run ruff format --check --no-cache .
uv run mypy
uv run pytest
```

## 13. Dừng và dữ liệu (persistent volumes)

- Dừng giữ dữ liệu: `docker compose stop` hoặc `docker compose down` (volume `postgres_data`, `minio_data` được giữ).
- **Không** dùng `docker compose down -v` trên môi trường có dữ liệu cần giữ (xóa volume).
- Xóa riêng stack test: `docker compose -p agriguard-test --env-file .env.test down -v` (chỉ dữ liệu test).

> **Cảnh báo persistent volume.** PostgreSQL chỉ đọc `DB_USER`/`DB_PASSWORD`/`DB_NAME` khi khởi tạo volume **lần đầu**; MinIO lưu user/policy trong volume `minio_data`. Sau đó, sửa giá trị trong `.env` **không** đổi mật khẩu đã lưu trong volume — ứng dụng sẽ báo `authentication_failed` (database) hoặc `permission_denied` (storage). Đổi credentials theo mục *Rotation credentials*, **không** xóa volume để "sửa" mật khẩu (mất toàn bộ dữ liệu).

## 13a. Rotation credentials (**NOT_VERIFIED** — chưa chạy trên development theo quyết định D05)

Nguyên tắc: đổi giá trị trong dịch vụ trước, cập nhật `.env` sau, rồi restart backend; không in secret ra terminal/log; không dùng `down -v`.

1. **PostgreSQL (`DB_PASSWORD`)**
   ```bash
   docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
   # trong psql:  \password <DB_USER>   (nhập mật khẩu mới, không lưu vào shell history)
   ```
   Cập nhật `DB_PASSWORD` trong `.env`, sau đó `docker compose up -d backend` (hoặc restart tiến trình host). Kiểm tra `/health/ready`.
2. **MinIO app user (`MINIO_SECRET_KEY`)** — bootstrap cố ý **không** đổi secret của user có sẵn. Đăng nhập console http://127.0.0.1:9011 bằng root → *Identity → Users →* `<MINIO_ACCESS_KEY>` → đổi Secret Key. Cập nhật `MINIO_SECRET_KEY` trong `.env`, chạy lại bootstrap (bước cuối xác nhận app credentials truy cập được mọi bucket), rồi restart backend.
3. **MinIO root (`MINIO_ROOT_PASSWORD`)** — root credentials lấy từ biến môi trường của container: cập nhật `MINIO_ROOT_PASSWORD` trong `.env`, rồi `docker compose up -d minio` (tạo lại container, giữ volume). App user và bucket không đổi.

## 14. Troubleshooting

| Triệu chứng | Nguyên nhân thường gặp |
|---|---|
| Khởi động báo `Field required` / `... must ...` | Thiếu hoặc sai biến trong `.env` |
| `/health/ready` 503, `database.reason=unreachable` | PostgreSQL chưa chạy hoặc sai `DB_HOST`/`DB_PORT` |
| `database.reason=authentication_failed` | Sai `DB_USER`/`DB_PASSWORD` (lưu ý: volume cũ giữ mật khẩu cũ) |
| `storage.reason=permission_denied` | Chưa chạy bootstrap hoặc sai app credentials (volume cũ giữ secret cũ) |
| Bootstrap exit code 2, "grants access" | Bucket có sẵn với policy cấp quyền; admin gỡ policy tường minh rồi chạy lại |
| Bootstrap exit code 2, "credentials were rejected" | App user có sẵn với secret khác `.env`; xem mục 13a |
| Test báo `Unsafe test configuration` | `.env.test` thiếu biến hoặc trỏ tới cấu hình không phải test (xem mục 11) |
| `storage.reason=bucket_missing` | Chưa chạy bootstrap |
| `Can't locate revision` trong container | Image cũ: `docker compose build backend` |
| `uv run --env-file` báo lỗi parse | Giá trị có khoảng trắng phải đặt trong dấu nháy kép |
| Khởi động báo `DEMO_*_PASSWORD is required` / `non-placeholder` | Bật demo auth nhưng thiếu hoặc dùng placeholder mật khẩu (mục 4) |
| API trả `503 AUTH_DISABLED` | `DEMO_AUTH_ENABLED=false` |
| API trả `401 SESSION_INVALID` sau khi restart | Session nằm trong bộ nhớ: đăng nhập lại |
| Tạo vườn trả `422 REGION_REQUIRED` | Chưa seed vùng trồng (mục 7a) hoặc có nhiều vùng mà thiếu `regionId` |
| Analyze trả `503 AI_DISABLED` | `AI_ENABLED=false` |
| Analyze trả `503 MODEL_NOT_READY`, readiness `ai: down` | Thiếu checkpoint hoặc SHA-256 không khớp (xem log khởi động) |
| Khởi động báo `IMAGE_URL_SECRET is required` | Bật demo auth mà chưa đặt `IMAGE_URL_SECRET` (mục 4) |
| `GET /detections/samples` trả `[]` | Chưa chạy `scripts.import_sample_images` (mục 7b) |
| Analyze trả `422 TRAP_SESSION_NOT_FOUND` | `capturedAt` không nằm trong phiên bẫy nào của trạm |
| Analyze trả `409 IMAGE_ALREADY_PROCESSED` | Ảnh này đã được xác minh trong cùng phiên bẫy |
| Link ảnh trả `403 IMAGE_TOKEN_EXPIRED` | Link hết hạn: gọi lại API để lấy link mới |

## 15. Frontend

- Frontend `bc15102_fe` mặc định gọi `http://localhost:8000/api/v1`; hiện vẫn chạy mock (`VITE_API_MODE=mock`).
- CORS mặc định cho phép `http://localhost:5173`, `:4173` và `https://agriguard-ai.agriguard.workers.dev`.
- Backend đã có mọi endpoint frontend dùng trong demo (BE-06…BE-08); frontend chưa chuyển sang API thật (BE-09). Từng phương thức service (78: 51 READY, 16 cần sửa frontend, 11 DEFERRED, 0 blocker): [FRONTEND_INTEGRATION_CHECKLIST.md](docs/api/FRONTEND_INTEGRATION_CHECKLIST.md); thay đổi ADAPT FD-05..FD-53: [FRONTEND_BACKEND_MAPPING.md](docs/api/FRONTEND_BACKEND_MAPPING.md). Tích hợp frontend: **NOT_VERIFIED**.

## 16. Chưa triển khai / giới hạn

- Ngưỡng cảnh báo 3 mức, DEMO_DEFAULT (0/5/7), chưa được chuyên gia xác nhận. Cảnh báo chỉ hướng dẫn kiểm tra thực địa — không đưa tên thuốc/liều lượng.
- Hai detection `VERIFIED` có trên development từ BE-07 (trước alert engine) **không** có cảnh báo; không tự đối soát (D08).
- Báo cáo backend xuất CSV (UTF-8); PDF/XLSX phía backend không có (frontend in/PDF phía trình duyệt).
- Cấu hình/lịch chụp chỉ là trạng thái mong muốn — không gửi xuống thiết bị.
- Demo Authentication **không** phải authentication production: không JWT/refresh token, không đổi/quên mật khẩu, không quản lý user; session mất khi restart; chỉ một worker.
- Đồng bộ thiết bị vật lý (STA-08): hoãn (OD-04); trạng thái `ONLINE` và telemetry không được nhập tay.
- AI: chỉ chức năng; không đánh giá accuracy, không benchmark. Một worker, inference CPU tuần tự (hàng đợi giới hạn). Object mồ côi (process chết giữa lưu ảnh và commit) chưa có công cụ đối soát — DEFERRED.
- Public HTTPS cho backend và MinIO (frontend chạy HTTPS): BE-10 — **NOT_VERIFIED**.
- Một worker; không scale ngang.
