# Database Design — AgriGuard AI

> **Trạng thái:** IMPLEMENTED (BE-05; sửa theo quyết định PO OD-09/OD-12 ở BE-06). ORM tại
> `src/db/models/`; migrations `20261219_409f024fc5ef_business_schema.py` (business schema, revises
> baseline `b78b5f088d47`) và `20261219_7c3e91d2a4b6_owner_decisions_od09_od12.py` (corrective,
> revises `409f024fc5ef`). 20 bảng nghiệp vụ. Kiểm chứng trên PostgreSQL 16 thật của stack
> `agriguard-test` (`tests/integration/test_database_schema_real.py`). Revision
> `20261219_951482655c72_historical_demo_observations.py` (BE-10A.1, revises `7c3e91d2a4b6`): quan sát
> lịch sử DEMO. Development database ở head `951482655c72` (BE-10A.1 — backup
> `backups/dev_before_be10a1.dump` trước khi upgrade; xem §10).
>
> Liên quan: [DATA_DICTIONARY.md](DATA_DICTIONARY.md) (từng cột),
> [API_SPECIFICATION.md](../api/API_SPECIFICATION.md),
> [FRONTEND_BACKEND_MAPPING.md](../api/FRONTEND_BACKEND_MAPPING.md),
> [DETECTION_WORKFLOW.md](../api/DETECTION_WORKFLOW.md).

## 1. Nguyên tắc

1. Mỗi bảng có use case từ một màn hình frontend hiện có (`bc15102_fe`); không thêm bảng "để dùng sau".
2. Dữ liệu dẫn xuất (dashboard, thống kê, snapshot trạm, mức rủi ro hiện tại, `newCount`) được **tính
   khi đọc**, không có bảng tổng hợp.
3. Toàn vẹn dữ liệu đặt ở database khi rẻ và chắc chắn: FK, composite FK "thuộc về", UNIQUE, CHECK.
   Quy tắc cần nhiều bảng hoặc nhiều dòng (ví dụ thứ tự ngưỡng, phiên bẫy không chồng thời gian) là
   service rule (BE-06 → BE-08).
4. Không lưu binary ảnh, base64 hay presigned URL. PostgreSQL chỉ giữ bucket + object key + metadata.
5. Không giá trị nông học (ngưỡng cảnh báo, lịch chụp) trong schema hay migration.
6. Không xóa lan truyền làm mất lịch sử giám sát.

## 2. Business domains

| Domain | Bảng | Màn hình frontend |
|---|---|---|
| Master data | `regions`, `farms`, `plots`, `stations`, `station_configs`, `trap_sessions`, `maintenance_records` | Vùng trồng, Chi tiết vườn, Trạm giám sát (tab cấu hình, phiên bẫy, bảo trì) |
| AI monitoring | `trap_images`, `detections`, `detection_boxes` | Nhận diện AI, Giám sát dịch hại, Dashboard, tab ảnh/kết quả của trạm |
| Business operations | `alerts`, `alert_events`, `journals`, `attachments`, `reports` | Cảnh báo, Nhật ký canh tác, Báo cáo |
| Settings & feed | `alert_thresholds`, `app_settings`, `notifications`, `notification_reads`, `activities` | Cài đặt (ngưỡng, lịch, thông báo), chuông thông báo, hoạt động gần đây |
| Authentication | — (không có bảng) | Demo accounts trong cấu hình (ADR-012); xem §4 |

Bảng **không** tạo (có căn cứ):

| Đề xuất ban đầu / frontend | Quyết định | Lý do |
|---|---|---|
| `monitoring_records` (frontend `MonitoringRecord`) | Không tạo bảng | Một "bản ghi giám sát" = một `detection` không bị `REJECTED`. `trapCount`, `newCount`, `riskLevel` tính khi đọc; lưu riêng sẽ trùng `captured_at`, trạm, phiên và lệch khi đổi ngưỡng. `MonitoringRecord.id` = `detectionId`. |
| `users`, `roles`, `permissions`, `sessions`, password/reset tokens | Không tạo | Demo Authentication (ADR-012/028); D03. |
| Bảng dashboard/summary | Không tạo | Tính từ dữ liệu (§8 của DETECTION_WORKFLOW). |
| Bảng nội dung báo cáo | Không tạo | Báo cáo lưu tham số; nội dung tính lại khi mở (frontend mock làm tương tự). |
| `station_configuration` lịch sử | Không tạo | Frontend chỉ có cấu hình hiện hành. |

## 3. ERD

Chỉ thể hiện khóa và cột quan hệ; đầy đủ ở DATA_DICTIONARY. Ký hiệu Mermaid:
`||--o{` một–nhiều, `||--o|` một–không/một, `}o--o|` nhiều–không/một (FK nullable).

```mermaid
erDiagram
    regions ||--o{ farms : "region_id"
    farms ||--o{ plots : "farm_id"
    plots ||--o{ stations : "(plot_id, farm_id)"
    stations ||--o| station_configs : "station_id (CASCADE)"
    stations ||--o{ trap_sessions : "station_id"
    stations ||--o{ maintenance_records : "station_id"
    trap_sessions ||--o{ trap_images : "(trap_session_id, station_id)"
    stations ||--o{ trap_images : "station_id"
    trap_images ||--o| detections : "trap_image_id UNIQUE"
    detections ||--o{ detection_boxes : "detection_id (CASCADE)"
    detections ||--o| alerts : "detection_id UNIQUE"
    trap_sessions ||--o{ alerts : "(trap_session_id, station_id)"
    alerts ||--o{ alert_events : "alert_id (CASCADE)"
    alerts ||--o{ attachments : "alert_id"
    farms ||--o{ journals : "farm_id"
    plots |o--o{ journals : "(plot_id, farm_id)"
    stations |o--o{ journals : "(station_id, farm_id)"
    alerts |o--o{ journals : "alert_id"
    trap_sessions |o--o| journals : "trap_session_id UNIQUE"
    journals ||--o{ attachments : "journal_id (CASCADE)"
    farms |o--o{ reports : "farm_id"
    plots |o--o{ reports : "plot_id"
    stations |o--o{ reports : "station_id"
    farms |o--o{ activities : "farm_id (SET NULL)"
    stations |o--o{ activities : "station_id (SET NULL)"
    notifications ||--o{ notification_reads : "notification_id (CASCADE)"

    regions {
        bigint id PK
        varchar code UK
    }
    farms {
        bigint id PK
        bigint region_id FK
        varchar code UK
        varchar status
    }
    plots {
        bigint id PK
        bigint farm_id FK
        varchar code "UK(farm_id, code)"
    }
    stations {
        bigint id PK
        varchar code UK
        bigint farm_id FK
        bigint plot_id FK
    }
    station_configs {
        bigint station_id PK, FK
    }
    trap_sessions {
        bigint id PK
        bigint station_id FK
        varchar status "<=1 ACTIVE / station"
        varchar origin "FIELD | DEMO_HISTORICAL"
        timestamptz started_at
        timestamptz ended_at
    }
    maintenance_records {
        bigint id PK
        bigint station_id FK
    }
    trap_images {
        bigint id PK
        bigint station_id FK
        bigint trap_session_id FK
        varchar bucket
        varchar object_key "UK(bucket, object_key)"
        varchar sha256 "UK(trap_session_id, sha256)"
        timestamptz captured_at
    }
    detections {
        bigint id PK
        bigint trap_image_id "FK, UK"
        int model_pest_count
        varchar verification_status
        int verified_count
    }
    detection_boxes {
        bigint id PK
        bigint detection_id FK
        varchar source
        float confidence
        float x1_y1_x2_y2
    }
    alerts {
        bigint id PK
        varchar code UK
        bigint station_id FK
        bigint trap_session_id FK
        bigint detection_id "FK, UK"
        varchar status
    }
    alert_events {
        bigint id PK
        bigint alert_id FK
    }
    journals {
        bigint id PK
        varchar code UK
        bigint farm_id FK
        bigint plot_id FK
        bigint station_id FK
        bigint alert_id FK
        bigint trap_session_id "FK, UK"
    }
    attachments {
        bigint id PK
        bigint alert_id FK
        bigint journal_id FK
    }
    reports {
        bigint id PK
        varchar code UK
    }
    alert_thresholds {
        varchar level PK
    }
    app_settings {
        smallint id PK "= 1"
    }
    notifications {
        bigint id PK
    }
    notification_reads {
        bigint notification_id PK,FK
        varchar actor_id PK
    }
    activities {
        bigint id PK
        bigint farm_id FK
        bigint station_id FK
    }
```

### 3.1. Quan hệ và cardinality

| Quan hệ | Cardinality | Bắt buộc | Ghi chú |
|---|---|---|---|
| region → farms | 1 : N | farm cần region | Frontend `FarmInput` không có `regionId` — xem OD-08 |
| farm → plots | 1 : N | có | `UNIQUE (farm_id, code)` |
| plot → stations | 1 : N | có | Composite FK `(plot_id, farm_id) → plots(id, farm_id)`: trạm không thể trỏ lô của vườn khác |
| station → station_config | 1 : 0..1 | — | PK = `station_id`; tạo cùng trạm |
| station → trap_sessions | 1 : N | — | Tối đa 1 `ACTIVE` (partial unique index). Phiên hiện hành = phiên `ACTIVE` (không lưu `current_trap_session_id` để tránh FK vòng) |
| trap_session → trap_images | 1 : N | ảnh cần phiên | Composite FK `(trap_session_id, station_id)`: phiên phải cùng trạm với ảnh |
| trap_image → detection | 1 : 0..1 | — | `UNIQUE (trap_image_id)`: không inference lại (§6) |
| detection → detection_boxes | 1 : N | — | 0 box là kết quả hợp lệ |
| detection → alert | 1 : 0..1 | — | `UNIQUE (detection_id)`: một quan sát sinh tối đa một cảnh báo |
| alert → alert_events | 1 : N | — | Lịch sử append-only |
| alert/journal → attachments | 1 : N | đúng một chủ | `CHECK num_nonnulls(alert_id, journal_id) = 1` |
| journal → trap_session | 0..1 : 0..1 | bắt buộc với `TRAP_REPLACEMENT` | `TrapSession.journalId` của frontend suy ra ngược |
| journal → alert | N : 0..1 | — | `Alert.journalIds` suy ra từ `journals.alert_id` |

## 4. Identifier strategy

| Loại | Chiến lược | Lý do |
|---|---|---|
| Khóa chính | `BIGINT GENERATED ALWAYS AS IDENTITY` | Đơn giản, có thứ tự, join rẻ; không cần sinh ID phân tán. Không dùng UUID mặc định (AGENTS §10). |
| ID trong API | Chuỗi số thập phân (`"42"`) | Frontend coi mọi `id` là `string` (`type ID = string`); FastAPI nhận lại chuỗi và parse thành int. |
| Mã hiển thị | `code` riêng, `UNIQUE`, `CHECK ~ '^[A-Z0-9][A-Z0-9._-]*$'` | Mã do người dùng nhập (`FARM-CP-001`, `CP-01`) hoặc do backend sinh (`CB-2026-0001`, `NK-0001`, `BC-0001`, `TS-...`). Không dùng làm khóa chính vì có thể sửa. |
| Object key MinIO | Backend sinh `<category>/<yyyy>/<mm>/<uuid4hex>.<ext>` | Xem DETECTION_WORKFLOW §5. Không chứa tên tệp người dùng; không chứa farm/station id vì trạm có thể đổi lô/vườn. |
| Actor | `VARCHAR(64)` = id demo account, không FK | Tài khoản demo nằm trong cấu hình (ADR-012). Migration path: tạo bảng `users` có cùng id rồi thêm FK `*_by → users.id` bằng một migration; không đổi kiểu cột. |
| Bảng một dòng / theo khóa tự nhiên | `app_settings.id = 1`, `alert_thresholds.level`, `station_configs.station_id` | Không cần identity. |

Số thứ tự trong mã (`CB-2026-0001`…) được service sinh từ `id` sau `flush` trong cùng transaction
(không cần sequence riêng; UNIQUE bảo vệ trùng).

## 5. Timestamp conventions

- Mọi cột thời điểm là `TIMESTAMPTZ`, ghi UTC (ADR-026). Không có `timestamp without time zone`
  (kiểm bằng test). `created_at`/`updated_at` có `DEFAULT now()`; `updated_at` được ORM cập nhật.
- API trả ISO 8601 có offset; frontend hiển thị Asia/Ho_Chi_Minh (ADR-027).
- Ngày lịch (`reports.period_from/to`) là `DATE` theo lịch Asia/Ho_Chi_Minh. Bộ lọc `from`/`to`
  (`YYYY-MM-DD`) của API được hiểu là `[from 00:00, to+1 00:00)` giờ Asia/Ho_Chi_Minh, đổi sang UTC
  trước khi truy vấn.
- Giờ trong ngày (`capture_times`, `digest_time`) là `TIME` giờ địa phương (không múi giờ).

| Cột | Ý nghĩa | Nguồn |
|---|---|---|
| `trap_images.captured_at` | Thời điểm chụp ảnh — **mọi thống kê theo thời gian dùng cột này** | Form field `capturedAt`; nếu thiếu → giờ backend nhận và `captured_at_source = 'UPLOAD_TIME'` |
| `trap_images.uploaded_at` | Thời điểm backend nhận ảnh (frontend `syncedAt`) | Server |
| `detections.processed_at` | Thời điểm inference hoàn tất | Server |
| `detections.verified_at` | Thời điểm người dùng xác minh | Server |
| `trap_sessions.started_at/ended_at` | Vòng đời tấm bẫy | Nhập khi tạo trạm / nhật ký thay bẫy |
| `alerts.acknowledged_at/resolved_at` | Mốc xử lý cảnh báo | Server |
| `journals.performed_at`, `maintenance_records.performed_at` | Thời điểm thực hiện công việc | Người dùng |
| `created_at`, `updated_at` | Vòng đời bản ghi | Server |

Upload time **không** được dùng thay capture time trừ khi không có thông tin, và trường hợp đó được
đánh dấu (`captured_at_source`).

`captured_at_source` (BE-10A.1): `CLIENT` = thời điểm chụp do client gửi, phải nằm trong một phiên có sẵn;
`UPLOAD_TIME` = không gửi, dùng giờ nhận; `DEMO_OBSERVATION` = **thời điểm quan sát do người dùng chọn** trong
chế độ quan sát lịch sử DEMO (`DEMO_HISTORICAL_OBSERVATIONS_ENABLED=true`) — dữ liệu phục vụ demo, không phải
quan sát thiết bị. Backend không dùng tên tệp hay EXIF để thay giá trị người dùng chọn.

## 6. Integrity constraints (tóm tắt)

Đầy đủ tên và biểu thức ở DATA_DICTIONARY. Tên theo naming convention của `src/db/base.py`
(`pk_`, `fk_`, `uq_`, `ck_`, `ix_`), dài ≤ 63 ký tự (unit test).

| Nhóm | Ràng buộc |
|---|---|
| Thuộc về | `stations (plot_id, farm_id) → plots`; `trap_images`/`alerts (trap_session_id, station_id) → trap_sessions`; `journals (plot_id, farm_id)`, `(station_id, farm_id)`, `(trap_session_id, station_id)` |
| Duy nhất | `code` của farms/stations/trap_sessions/alerts/journals/reports/regions; `plots (farm_id, code)`; `trap_images (bucket, object_key)`, `(trap_session_id, sha256)` khi `captured_at_source <> 'DEMO_OBSERVATION'` (OD-12), `(station_id, captured_at, sha256)` khi `= 'DEMO_OBSERVATION'` (BE-10A.1); `notification_reads (notification_id, actor_id)` (PK, OD-09); `detections (trap_image_id)`; `alerts (detection_id)`; `journals (trap_session_id)`; `attachments (bucket, object_key)`; `station_configs.device_code` khi khác rỗng; một phiên `ACTIVE`/trạm |
| Số đếm | `model_pest_count >= 0`, `model_detection_count >= model_pest_count`, `verified_count >= 0`, `alerts.pest_count >= threshold_min_count >= 0`, `tree_count`, `pending_images`, `min_count >= 0` |
| Confidence | `detection_boxes`: `MODEL` ⇒ `confidence ∈ [0,1]`; `MANUAL` ⇒ `confidence IS NULL`; `detections.confidence_threshold ∈ (0,1)`, `iou_threshold ∈ (0,1]` |
| Bounding box | `x1 >= 0`, `y1 >= 0`, `x2 > x1`, `y2 > y1` (pixel). Cận trên (≤ kích thước ảnh) do engine (`InferenceResult`) và service kiểm tra |
| Trạng thái | Enum = `VARCHAR(32)` + CHECK; `trap_sessions`: `ACTIVE ⇔ ended_at IS NULL`, `ended_at > started_at`, `origin = 'DEMO_HISTORICAL' ⇒ status = 'CLOSED'` (BE-10A.1); `detections`: `PENDING ⇔ verified_at IS NULL`, `VERIFIED/ADJUSTED ⇔ verified_count IS NOT NULL`; `alerts`: `RESOLVED ⇔ resolved_at IS NOT NULL`, `RESOLVED ⇒ resolution_note` không rỗng; `journals`: `TRAP_REPLACEMENT ⇔ trap_session_id IS NOT NULL` và cần `station_id` |
| Metadata ảnh | `content_type ∈ {image/jpeg, image/png}`, `size_bytes > 0`, `sha256` 64 hex, `width/height > 0`, `object_key` không rỗng; `farms.image_ref ~ '^illustration:'` (không data URL) |
| Cấu hình | `app_settings.id = 1`; `alert_thresholds`: `NORMAL ⇒ min_count = 0` |
| Địa lý | lat ∈ [-90, 90], lng ∈ [-180, 180]; `battery_percent ∈ [0,100]`; `planting_year ∈ [1900, 2100]` |

Service rules (không đặt ở DB; phiên bẫy IMPLEMENTED + test ở BE-06, phần còn lại BE-07 → BE-08):
phiên bẫy của một trạm không chồng thời gian (khóa hàng `stations` `FOR UPDATE` khi mở/đóng phiên) và
`captured_at` nằm trong phiên; box nằm trong ảnh; ngưỡng tăng dần; chuyển trạng thái cảnh báo
chỉ tiến (trừ mở lại `RESOLVED → IN_PROGRESS`); chỉ box `MODEL` bị đánh dấu, không bị sửa tọa độ.

## 7. Indexes

PostgreSQL không tự index FK. Mỗi index dưới đây phục vụ một query pattern của frontend; không
benchmark.

| Index | Query pattern |
|---|---|
| `ix_trap_images_station_id_captured_at` | Ảnh/quan sát mới nhất theo trạm (snapshot trạm, dashboard), tab ảnh của trạm, lọc theo khoảng thời gian |
| `ix_trap_images_trap_session_id_captured_at` | `newCount` (LAG theo phiên), thống kê theo phiên bẫy |
| `uq_trap_images_trap_session_id_sha256` | Chống upload trùng trong một phiên bẫy + tra cứu idempotent (OD-12, thay `uq_trap_images_station_id_sha256` ở `7c3e91d2a4b6`). Từ `951482655c72`: **unique index một phần** `WHERE captured_at_source <> 'DEMO_OBSERVATION'` (cùng tên) |
| `uq_trap_images_demo_observation` | (BE-10A.1) Unique một phần `(station_id, captured_at, sha256) WHERE captured_at_source = 'DEMO_OBSERVATION'`: cho phép dùng lại cùng ảnh ở thời điểm khác, chặn trùng cùng trạm + thời điểm + ảnh, kể cả request đồng thời |
| `ix_detections_verification_status` | Lọc `?verification=PENDING`, số bản ghi chờ xác minh |
| `uq_detections_trap_image_id` | Join ảnh ↔ kết quả (UNIQUE kiêm index) |
| `ix_detection_boxes_detection_id` | Tải box của một kết quả |
| `ix_alerts_status` | Đếm/lọc cảnh báo mở (badge, dashboard) |
| `ix_alerts_station_id_created_at` | Cảnh báo theo trạm/vườn và thời gian |
| `ix_alerts_trap_session_id` | Quy tắc phát sinh cảnh báo theo phiên bẫy |
| `ix_alert_events_alert_id_created_at` | Lịch sử cảnh báo |
| `ix_journals_farm_id_performed_at`, `ix_journals_station_id`, `ix_journals_alert_id` | Danh sách nhật ký theo vườn + thời gian, theo trạm, theo cảnh báo |
| `ix_trap_sessions_station_id_started_at` | Danh sách phiên của trạm; tìm phiên chứa `captured_at` |
| `uq_trap_sessions_one_active_per_station` | Phiên hiện hành (partial unique) |
| `ix_stations_farm_id`, `ix_stations_plot_id_farm_id`, `ix_farms_region_id` | Lọc trạm theo vườn/lô; FK lookup |
| `ix_maintenance_records_station_id_performed_at` | Tab bảo trì |
| `ix_activities_created_at`, `ix_activities_farm_id_created_at`, `ix_activities_station_id` | Feed hoạt động (toàn bộ / theo vườn); SET NULL khi xóa trạm |
| `ix_notifications_created_at` | Danh sách thông báo mới nhất |
| `pk_notification_reads` | Thông báo đã đọc của một tài khoản (OD-09) |
| `ix_reports_*` | Danh sách báo cáo; FK lookup khi xóa phạm vi |
| `ix_attachments_alert_id`, `ix_attachments_journal_id` | Ảnh đính kèm theo chủ |

## 8. Delete semantics

| Entity | API xóa? | Hành vi |
|---|---|---|
| Region | Không | RESTRICT khi còn farm |
| Farm | `DELETE /farms/{id}` | 409 nếu còn plot, station, journal hoặc report (RESTRICT). Service xóa các plot **không có trạm** trong cùng transaction. Không xóa nhật ký |
| Plot | `DELETE /plots/{id}` | 409 nếu còn station/journal/report |
| Station | `DELETE /stations/{id}` | 409 `STATION_HAS_HISTORY` nếu có ảnh/cảnh báo/nhật ký/báo cáo/bảo trì. Nếu chưa có lịch sử (IMPLEMENTED BE-06): service xóa các phiên bẫy (chưa có ảnh); `station_configs` CASCADE; `activities.station_id` SET NULL |
| Trap session | Không trực tiếp | Đóng/mở bằng TRAP-01/02 (BE-06). Xóa chỉ khi xóa nhật ký thay bẫy chưa có ảnh (BE-08): service xóa phiên và mở lại phiên trước (frontend mock) |
| Trap image + detection `PENDING` | `DELETE /detections/{id}` (discard) | Service xóa detection (boxes CASCADE) rồi image, sau đó xóa object MinIO best-effort |
| Detection đã xác minh/REJECTED | Không | Lịch sử; alert RESTRICT |
| Alert | Không | Lịch sử (events CASCADE chỉ là một phần aggregate) |
| Journal | `DELETE /journals/{id}` | Attachments CASCADE (service xóa object best-effort). Nhật ký thay bẫy mà phiên đã có ảnh → 409 |
| Maintenance record | `DELETE /maintenance/{id}` | Xóa cứng |
| Report | `DELETE /reports/{id}` | Xóa cứng (chỉ tham số) |
| Notification, activity | Không | Append-only |

Không soft delete. Trạng thái `ARCHIVED` (farm) và `OFFLINE`/`MAINTENANCE` (station) là cách "ngừng
dùng" mà không mất lịch sử.

## 9. Counting semantics (tóm tắt)

Chi tiết và công thức: [DETECTION_WORKFLOW.md §8](../api/DETECTION_WORKFLOW.md#8-counting-semantics).

1. **Model count** — `detections.model_pest_count`: số rầy model phát hiện trên **một ảnh**.
2. **Trap count** (số rầy quan sát trên bẫy tại thời điểm chụp) — `COALESCE(verified_count, model_pest_count)`
   của một quan sát không `REJECTED`.
3. **New count** (ước lượng rầy mới giữa hai lần chụp) — chênh lệch trap count với quan sát trước đó
   **trong cùng phiên bẫy**; `NULL` khi giảm. Không phải số chính xác.

Không bao giờ cộng dồn trap count của nhiều ảnh cùng một phiên.

## 10. Migration strategy

- Baseline `b78b5f088d47` (rỗng) giữ nguyên; business schema là revision `409f024fc5ef`
  (autogenerate từ ORM rồi review thủ công: thứ tự FK, CHECK của enum có tên, partial index,
  downgrade ngược thứ tự). Không tạo PostgreSQL ENUM type nên downgrade không để lại type.
- Corrective revision `7c3e91d2a4b6` (BE-06, quyết định PO OD-09, OD-12; không sửa `409f024fc5ef`):
  tạo `notification_reads`, bỏ `notifications.read_at`, đổi `uq_trap_images_station_id_sha256` →
  `uq_trap_images_trap_session_id_sha256`. Upgrade an toàn với bảng rỗng và có dữ liệu (ràng buộc
  mới yếu hơn ràng buộc cũ vì phiên bẫy thuộc một trạm); `read_at` cũ không chuyển đổi (chưa có API
  ghi). Downgrade chỉ dùng cho test DB.
- Revision `951482655c72` (BE-10A.1, không sửa revision cũ): thêm `trap_sessions.origin`
  (`VARCHAR(32) NOT NULL DEFAULT 'FIELD'`, CHECK `ck_trap_sessions_origin`), CHECK
  `ck_trap_sessions_demo_historical_closed`, mở rộng CHECK `ck_trap_images_captured_at_source` thêm
  `DEMO_OBSERVATION`, đổi unique constraint `uq_trap_images_trap_session_id_sha256` thành unique index
  một phần cùng tên và thêm `uq_trap_images_demo_observation`. Additive: bản ghi cũ nhận `origin = 'FIELD'`,
  không đổi dữ liệu. Downgrade từ chối (RAISE EXCEPTION) khi đã có phiên `DEMO_HISTORICAL` hoặc ảnh
  `DEMO_OBSERVATION`; chỉ dùng cho test DB. Development DB upgrade ngày 19/12/2026 sau backup.
- Migration không chèn dữ liệu. Dữ liệu demo (vùng, vườn, lô, trạm, cấu hình, phiên bẫy, cài đặt,
  ngưỡng DEMO_DEFAULT — OD-05) tạo bằng lệnh tường minh `uv run python -m scripts.seed_demo` (BE-06):
  một transaction, chỉ chèn bản ghi thiếu theo khóa tự nhiên (không ghi đè, không xóa), từ chối
  `APP_ENV=production`, không chạy khi khởi động.
- Ứng dụng **không** chạy migration khi khởi động; không `create_all()`.
- Thay đổi sau này: revision mới, additive khi có thể; không sửa revision đã apply.
- Kiểm chứng (test DB): fresh database → head; baseline → head; reflection khớp ORM;
  `alembic check` không có diff; downgrade về baseline → re-upgrade.

Lệnh đã kiểm chứng (test stack):

```bash
docker compose -p agriguard-test --env-file .env.test up -d --wait postgres
uv run --env-file .env.test alembic upgrade head
uv run --env-file .env.test alembic current        # 7c3e91d2a4b6 (head)
uv run --env-file .env.test alembic check          # No new upgrade operations detected.
```

Development database (OD-14; đã chạy ở BE-06 sau backup `pg_dump -Fc`: b78b5f088d47 → 409f024fc5ef
→ 7c3e91d2a4b6):

```bash
docker compose up -d --wait postgres
uv run alembic current                              # 7c3e91d2a4b6 (head)
uv run alembic upgrade head                         # không làm gì nếu đã ở head
uv run alembic check                                # No new upgrade operations detected.
```

Không chạy `alembic downgrade` trên development database: downgrade xóa toàn bộ bảng nghiệp vụ.

## 11. Ngoài phạm vi / deferred

- Lịch sử inference nhiều lần cho một ảnh (re-inference) — DEFERRED; khi cần: bỏ
  `uq_detections_trap_image_id`, thêm cờ "current".
- Lưu inference thất bại — DEFERRED (hiện chỉ log có request ID).
- Exclusion constraint chống phiên bẫy chồng thời gian (cần `btree_gist`) — service rule.
- Bảng `users` thật — sau giai đoạn demo (migration path ở §4).
