# Data Dictionary — AgriGuard AI

> Sinh từ ORM metadata thật (`src/db/models/`, head Alembic `951482655c72` = business schema
> `409f024fc5ef` + corrective OD-09/OD-12 `7c3e91d2a4b6` + quan sát lịch sử DEMO BE-10A.1) và bổ sung ý
> nghĩa nghiệp vụ. Khi model thay đổi phải cập nhật tài liệu này cùng migration.
> Thiết kế tổng thể: [DATABASE_DESIGN.md](DATABASE_DESIGN.md).

Quy ước:

- `Null`: `YES` = cho phép NULL. `Default` là default phía server (PostgreSQL).
- `Key`: `PK`, `FK → bảng.cột (ON DELETE)`, `UQ` (thuộc unique constraint/index).
- Enum lưu `VARCHAR(32)` + `CHECK` tên `ck_<bảng>_<cột>`; giá trị liệt kê ở cột Constraint.
- `Frontend` là trường TypeScript tương ứng trong `bc15102_fe/src/types` (`—` = không lộ ra API;
  "suy ra" = API tính từ dữ liệu khác).
- Thời gian: `TIMESTAMPTZ` lưu UTC; API trả ISO 8601 có offset.

## `regions`

Growing region (frontend `Region`); reference data for farms.

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã vùng, duy nhất. | `Region.code` |
| `name` | VARCHAR(200) | NO |  |  |  | Tên vùng trồng. | `Region.name` |
| `province` | VARCHAR(100) | NO |  |  |  | Tỉnh. | `Region.province` |
| `center_lat` | DOUBLE PRECISION | NO |  |  |  | Vĩ độ tâm vùng. | `Region.center.lat` |
| `center_lng` | DOUBLE PRECISION | NO |  |  |  | Kinh độ tâm vùng. | `Region.center.lng` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_regions_center_lat_range`: `center_lat BETWEEN -90 AND 90`
- `ck_regions_center_lng_range`: `center_lng BETWEEN -180 AND 180`
- `ck_regions_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `uq_regions_code`: UNIQUE (code)

## `farms`

Orchard (frontend `Farm`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `region_id` | BIGINT | NO |  | FK → regions.id (RESTRICT) |  | Vùng trồng chứa vườn. | `Farm.regionId` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã vườn (chữ in hoa), duy nhất. | `Farm.code` |
| `name` | VARCHAR(200) | NO |  |  |  | Tên vườn. | `Farm.name` |
| `address` | VARCHAR(500) | NO | `''` |  |  | Địa chỉ. | `Farm.address` |
| `province` | VARCHAR(100) | NO | `''` |  |  | Tỉnh. | `Farm.province` |
| `area_ha` | DOUBLE PRECISION | NO |  |  |  | Diện tích (ha). | `Farm.areaHa` |
| `crop` | VARCHAR(100) | NO | `''` |  |  | Cây trồng. | `Farm.crop` |
| `varieties` | VARCHAR(100)[] | NO | `'{}'::varchar[]` |  |  | Danh sách giống. | `Farm.varieties` |
| `owner_name` | VARCHAR(200) | NO | `''` |  |  | Tên chủ vườn (dữ liệu demo). | `Farm.ownerName` |
| `owner_phone` | VARCHAR(32) | NO | `''` |  |  | SĐT chủ vườn (dữ liệu demo). | `Farm.ownerPhone` |
| `status` | VARCHAR(32) | NO |  |  | ACTIVE, PAUSED, ARCHIVED | Trạng thái giám sát. | `Farm.status` |
| `latitude` | DOUBLE PRECISION | NO |  |  |  | Vĩ độ. | `Farm.location.lat` |
| `longitude` | DOUBLE PRECISION | NO |  |  |  | Kinh độ. | `Farm.location.lng` |
| `image_ref` | VARCHAR(64) | NO | `illustration:orchard-1` |  |  | Ảnh minh họa dựng sẵn `illustration:<variant>`; không bao giờ là data URL. | `Farm.imageRef` |
| `description` | TEXT | NO | `''` |  |  | Mô tả. | `Farm.description` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_farms_area_non_negative`: `area_ha >= 0`
- `ck_farms_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_farms_image_ref_format`: `image_ref ~ '^illustration:[a-z0-9-]+$'`
- `ck_farms_latitude_range`: `latitude BETWEEN -90 AND 90`
- `ck_farms_longitude_range`: `longitude BETWEEN -180 AND 180`
- `uq_farms_code`: UNIQUE (code)
- `ix_farms_region_id`: `CREATE INDEX ix_farms_region_id ON farms (region_id)`

## `plots`

Production plot inside a farm (frontend `Plot`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK; UQ |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `farm_id` | BIGINT | NO |  | FK → farms.id (RESTRICT); UQ |  | Vườn chứa lô. | `Plot.farmId` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã lô, duy nhất trong vườn. | `Plot.code` |
| `name` | VARCHAR(200) | NO |  |  |  | Tên lô. | `Plot.name` |
| `area_ha` | DOUBLE PRECISION | NO |  |  |  | Diện tích (ha). | `Plot.areaHa` |
| `variety` | VARCHAR(100) | NO | `''` |  |  | Giống. | `Plot.variety` |
| `planting_year` | SMALLINT | NO |  |  |  | Năm trồng. | `Plot.plantingYear` |
| `tree_count` | INTEGER | NO | `0` |  |  | Số cây. | `Plot.treeCount` |
| `schematic` | JSONB | YES |  |  |  | Vị trí hiển thị trên sơ đồ `{x,y,w,h}` (0–1). | `Plot.schematic` |
| `boundary` | JSONB | NO | `'[]'::jsonb` |  |  | Đa giác ranh giới `[{lat,lng}]` (hiển thị). | `Plot.boundary` |
| `note` | TEXT | NO | `''` |  |  | Ghi chú. | `Plot.note` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_plots_area_non_negative`: `area_ha >= 0`
- `ck_plots_boundary_is_array`: `jsonb_typeof(boundary) = 'array'`
- `ck_plots_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_plots_planting_year_range`: `planting_year BETWEEN 1900 AND 2100`
- `ck_plots_tree_count_non_negative`: `tree_count >= 0`
- `uq_plots_farm_id_code`: UNIQUE (farm_id, code)
- `uq_plots_id_farm_id`: UNIQUE (id, farm_id)

## `stations`

Smart sticky-trap station (frontend `Station`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK; UQ |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã trạm (chữ in hoa), duy nhất. | `Station.code` |
| `name` | VARCHAR(200) | NO |  |  |  | Tên trạm. | `Station.name` |
| `farm_id` | BIGINT | NO |  | FK → farms.id (RESTRICT); FK → plots.farm_id (RESTRICT); UQ |  | Vườn (khớp vườn của lô — composite FK). | `Station.farmId` |
| `plot_id` | BIGINT | NO |  | FK → plots.id (RESTRICT) |  | Lô đặt trạm. | `Station.plotId` |
| `device_status` | VARCHAR(32) | NO |  |  | ONLINE, OFFLINE, MAINTENANCE, ERROR | Trạng thái thiết bị (nhập tay ở demo). | `Station.deviceStatus` |
| `sync_status` | VARCHAR(32) | NO | `NEVER` |  | SYNCED, PENDING, FAILED, NEVER | Trạng thái đồng bộ. | `Station.syncStatus` |
| `latitude` | DOUBLE PRECISION | NO |  |  |  | Vĩ độ. | `Station.location.lat` |
| `longitude` | DOUBLE PRECISION | NO |  |  |  | Kinh độ. | `Station.location.lng` |
| `schematic` | JSONB | YES |  |  |  | Vị trí trên sơ đồ `{x,y}` (0–1). | `Station.schematic` |
| `installed_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm lắp đặt. | `Station.installedAt` |
| `last_sync_at` | TIMESTAMP WITH TIME ZONE | YES |  |  |  | Lần gần nhất dữ liệu của trạm được nhận (upload ảnh/đồng bộ). | `Station.lastSyncAt` |
| `pending_images` | INTEGER | NO | `0` |  |  | Số ảnh chờ đồng bộ (telemetry; demo = 0). | `Station.pendingImages` |
| `battery_percent` | SMALLINT | YES |  |  |  | Pin (%) nếu biết. | `Station.batteryPercent` |
| `signal_label` | VARCHAR(64) | YES |  |  |  | Mô tả tín hiệu nếu biết. | `Station.signalLabel` |
| `note` | TEXT | NO | `''` |  |  | Ghi chú. | `Station.note` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_stations_battery_percent_range`: `battery_percent BETWEEN 0 AND 100`
- `ck_stations_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_stations_latitude_range`: `latitude BETWEEN -90 AND 90`
- `ck_stations_longitude_range`: `longitude BETWEEN -180 AND 180`
- `ck_stations_pending_images_non_negative`: `pending_images >= 0`
- `fk_stations_plot_id_plots`: FOREIGN KEY (plot_id, farm_id) → plots (id, farm_id) ON DELETE RESTRICT
- `uq_stations_code`: UNIQUE (code)
- `uq_stations_id_farm_id`: UNIQUE (id, farm_id)
- `ix_stations_farm_id`: `CREATE INDEX ix_stations_farm_id ON stations (farm_id)`
- `ix_stations_plot_id_farm_id`: `CREATE INDEX ix_stations_plot_id_farm_id ON stations (plot_id, farm_id)`

## `station_configs`

Device configuration of one station (frontend `StationConfiguration`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `station_id` | BIGINT | NO |  | PK; FK → stations.id (CASCADE) |  | Trạm (1:1); cũng là `id` trả cho frontend. | `StationConfiguration.id/stationId` |
| `device_code` | VARCHAR(64) | NO | `''` |  |  | Mã thiết bị; duy nhất khi khác rỗng. | `deviceCode` |
| `firmware_version` | VARCHAR(32) | YES |  |  |  | Phiên bản firmware. | `firmwareVersion` |
| `install_position` | VARCHAR(200) | NO | `''` |  |  | Vị trí lắp. | `installPosition` |
| `pole_height_m` | DOUBLE PRECISION | YES |  |  |  | Chiều cao cột (m). | `poleHeightM` |
| `capture_times` | TIME WITHOUT TIME ZONE[] | NO | `'{}'::time[]` |  |  | Giờ chụp trong ngày (giờ địa phương). | `captureTimes` (`HH:mm`) |
| `capture_frequency` | VARCHAR(32) | NO |  |  | DAILY, TWICE_DAILY, EVERY_6H, EVERY_12H | Tần suất chụp. | `captureFrequency` |
| `flash_enabled` | BOOLEAN | NO | `true` |  |  | Bật đèn flash. | `flashEnabled` |
| `sync_method` | VARCHAR(200) | NO | `''` |  |  | Phương thức đồng bộ (mô tả). | `syncMethod` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_station_configs_pole_height_positive`: `pole_height_m > 0`
- `uq_station_configs_device_code`: `CREATE UNIQUE INDEX uq_station_configs_device_code ON station_configs (device_code) WHERE device_code <> ''`

## `trap_sessions`

Lifetime of one sticky trap sheet at a station (frontend `TrapSession`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK; UQ |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã phiên bẫy, duy nhất. | `TrapSession.code` |
| `station_id` | BIGINT | NO |  | FK → stations.id (RESTRICT); UQ |  | Trạm. | `TrapSession.stationId` |
| `started_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm lắp tấm bẫy. | `TrapSession.startedAt` |
| `ended_at` | TIMESTAMP WITH TIME ZONE | YES |  |  |  | Thời điểm thay/thu tấm bẫy; NULL khi ACTIVE. | `TrapSession.endedAt` |
| `status` | VARCHAR(32) | NO |  |  | ACTIVE, CLOSED | ACTIVE (tối đa 1/trạm) hoặc CLOSED. | `TrapSession.status` |
| `trap_type` | VARCHAR(200) | NO | `''` |  |  | Loại bẫy. | `TrapSession.trapType` |
| `note` | TEXT | NO | `''` |  |  | Ghi chú. | `TrapSession.note` |
| `origin` | VARCHAR(32) | NO | `'FIELD'` |  | FIELD, DEMO_HISTORICAL | FIELD: phiên bẫy thật tại vườn. DEMO_HISTORICAL: phiên lịch sử DEMO backend tự tạo khi nhập quan sát quá khứ (BE-10A.1); luôn CLOSED, `trap_type` rỗng, ghi chú nêu rõ không phải phiên tại vườn. | `TrapSession.origin` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_trap_sessions_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_trap_sessions_ended_after_started`: `ended_at IS NULL OR ended_at > started_at`
- `ck_trap_sessions_origin`: `origin IN ('FIELD', 'DEMO_HISTORICAL')`
- `ck_trap_sessions_demo_historical_closed`: `origin = 'FIELD' OR status = 'CLOSED'`
- `ck_trap_sessions_status_matches_ended_at`: `(status = 'ACTIVE' AND ended_at IS NULL) OR (status = 'CLOSED' AND ended_at IS NOT NULL)`
- `uq_trap_sessions_code`: UNIQUE (code)
- `uq_trap_sessions_id_station_id`: UNIQUE (id, station_id)
- `ix_trap_sessions_station_id_started_at`: `CREATE INDEX ix_trap_sessions_station_id_started_at ON trap_sessions (station_id, started_at)`
- `uq_trap_sessions_one_active_per_station`: `CREATE UNIQUE INDEX uq_trap_sessions_one_active_per_station ON trap_sessions (station_id) WHERE status = 'ACTIVE'`

## `maintenance_records`

Device maintenance log entry (frontend `MaintenanceRecord`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `station_id` | BIGINT | NO |  | FK → stations.id (RESTRICT) |  | Trạm. | `MaintenanceRecord.stationId` |
| `type` | VARCHAR(32) | NO |  |  | INSTALLATION, CAMERA_CLEANING, BATTERY, FIRMWARE, REPAIR, INSPECTION | Loại bảo trì. | `type` |
| `title` | VARCHAR(300) | NO |  |  |  | Tiêu đề. | `title` |
| `description` | TEXT | NO | `''` |  |  | Mô tả. | `description` |
| `performed_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm thực hiện. | `performedAt` |
| `performed_by` | VARCHAR(200) | NO |  |  |  | Người thực hiện (văn bản tự do). | `performedBy` |
| `result` | VARCHAR(32) | NO |  |  | OK, NEEDS_FOLLOW_UP | Kết quả. | `result` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |

Constraints và indexes cấp bảng:

- `ix_maintenance_records_station_id_performed_at`: `CREATE INDEX ix_maintenance_records_station_id_performed_at ON maintenance_records (station_id, performed_at)`

## `trap_images`

Original trap photo stored in MinIO (frontend `CaptureImage`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `station_id` | BIGINT | NO |  | FK → stations.id (RESTRICT); FK → trap_sessions.station_id (RESTRICT) |  | Trạm chụp ảnh. | `CaptureImage.stationId` |
| `trap_session_id` | BIGINT | NO |  | FK → trap_sessions.id (RESTRICT); UQ |  | Phiên bẫy chứa `captured_at` (cùng trạm — composite FK). | `CaptureImage.trapSessionId` |
| `source` | VARCHAR(32) | NO |  |  | UPLOAD, SAMPLE, STATION | Nguồn ảnh. | `CaptureImage.source` |
| `original_filename` | VARCHAR(255) | NO |  |  |  | Tên tệp người dùng (chỉ hiển thị). | `CaptureImage.fileName` |
| `bucket` | VARCHAR(63) | NO |  | UQ |  | Bucket MinIO (private). | — (nội bộ) |
| `object_key` | VARCHAR(512) | NO |  | UQ |  | Object key do backend sinh. | — (nội bộ; API trả URL ngắn hạn `imageRef`) |
| `content_type` | VARCHAR(32) | NO |  |  |  | MIME đã kiểm tra từ nội dung. | — |
| `size_bytes` | BIGINT | NO |  |  |  | Kích thước tệp (byte). | — |
| `sha256` | VARCHAR(64) | NO |  | UQ |  | SHA-256 nội dung ảnh gốc. | — |
| `width` | INTEGER | NO |  |  |  | Chiều rộng pixel (sau EXIF orientation). | `CaptureImage.width` |
| `height` | INTEGER | NO |  |  |  | Chiều cao pixel. | `CaptureImage.height` |
| `captured_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm chụp (counting dùng trường này). | `CaptureImage.capturedAt` |
| `captured_at_source` | VARCHAR(32) | NO |  |  | CLIENT, UPLOAD_TIME, DEMO_OBSERVATION | CLIENT: người dùng cung cấp, nằm trong phiên có sẵn; UPLOAD_TIME: không có, dùng giờ nhận; DEMO_OBSERVATION: thời điểm quan sát do người dùng chọn ở chế độ quan sát lịch sử DEMO (BE-10A.1). | `capturedAtSource` (mới) |
| `uploaded_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm backend nhận ảnh. | `CaptureImage.syncedAt` |
| `uploaded_by` | VARCHAR(64) | YES |  |  |  | Demo account upload. | — |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |

Constraints và indexes cấp bảng:

- `ck_trap_images_content_type_supported`: `content_type IN ('image/jpeg', 'image/png')`
- `ck_trap_images_dimensions_positive`: `width > 0 AND height > 0`
- `ck_trap_images_object_key_not_empty`: `length(object_key) > 0`
- `ck_trap_images_sha256_format`: `sha256 ~ '^[0-9a-f]{64}$'`
- `ck_trap_images_size_positive`: `size_bytes > 0`
- `fk_trap_images_trap_session_id_trap_sessions`: FOREIGN KEY (trap_session_id, station_id) → trap_sessions (id, station_id) ON DELETE RESTRICT
- `uq_trap_images_bucket_object_key`: UNIQUE (bucket, object_key)
- `uq_trap_images_trap_session_id_sha256`: `CREATE UNIQUE INDEX uq_trap_images_trap_session_id_sha256 ON trap_images (trap_session_id, sha256) WHERE captured_at_source <> 'DEMO_OBSERVATION'` (unique constraint trước `951482655c72`)
- `uq_trap_images_demo_observation`: `CREATE UNIQUE INDEX uq_trap_images_demo_observation ON trap_images (station_id, captured_at, sha256) WHERE captured_at_source = 'DEMO_OBSERVATION'` (BE-10A.1)
- `ix_trap_images_station_id_captured_at`: `CREATE INDEX ix_trap_images_station_id_captured_at ON trap_images (station_id, captured_at)`
- `ix_trap_images_trap_session_id_captured_at`: `CREATE INDEX ix_trap_images_trap_session_id_captured_at ON trap_images (trap_session_id, captured_at)`

## `detections`

Result of one successful inference on one trap image (frontend `DetectionResult`) plus its human verification.

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `trap_image_id` | BIGINT | NO |  | FK → trap_images.id (RESTRICT); UQ |  | Ảnh (1:1). | `DetectionResult.imageId` |
| `model_version` | VARCHAR(64) | NO |  |  |  | Phiên bản model (`v3`). | `modelName` (ghép) |
| `model_architecture` | VARCHAR(64) | NO |  |  |  | Kiến trúc (`yolo26n`). | `modelName` (ghép) |
| `model_sha256` | VARCHAR(64) | NO |  |  |  | SHA-256 checkpoint đã dùng. | — |
| `inference_device` | VARCHAR(16) | NO |  |  |  | Thiết bị inference. | — |
| `image_size` | INTEGER | NO |  |  |  | `imgsz`. | — |
| `confidence_threshold` | DOUBLE PRECISION | NO |  |  |  | Ngưỡng confidence đã dùng. | — |
| `iou_threshold` | DOUBLE PRECISION | NO |  |  |  | Ngưỡng IoU NMS. | — |
| `max_detections` | INTEGER | NO |  |  |  | `max_det`. | — |
| `target_class_id` | SMALLINT | NO |  |  |  | Class mục tiêu. | — |
| `target_class_name` | VARCHAR(64) | NO |  |  |  | Tên class mục tiêu (`ray_chong_canh`). | `targetName` (ánh xạ hiển thị) |
| `model_pest_count` | INTEGER | NO |  |  |  | Số rầy model phát hiện trên ảnh (ngữ nghĩa 1). | `DetectionResult.rawCount` |
| `model_detection_count` | INTEGER | NO |  |  |  | Tổng detection mọi class. | — |
| `queue_ms` | DOUBLE PRECISION | NO |  |  |  | Thời gian chờ hàng đợi inference. | — |
| `inference_ms` | DOUBLE PRECISION | NO |  |  |  | Thời gian inference. | `processingMs` |
| `processed_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm inference hoàn tất. | `DetectionResult.createdAt` |
| `annotated_bucket` | VARCHAR(63) | YES |  | UQ |  | Bucket ảnh annotated (NULL nếu không tạo được). | — |
| `annotated_object_key` | VARCHAR(512) | YES |  | UQ |  | Object key ảnh annotated. | `annotatedImageRef` (URL, mới) |
| `verification_status` | VARCHAR(32) | NO | `PENDING` |  | PENDING, VERIFIED, ADJUSTED, REJECTED | Trạng thái xác minh. | `DetectionResult.verification` |
| `verified_count` | INTEGER | YES |  |  |  | Số rầy sau xác minh; có khi VERIFIED/ADJUSTED (ngữ nghĩa 2). | `DetectionResult.count` |
| `verified_by` | VARCHAR(64) | YES |  |  |  | Demo account xác minh. | `verifiedBy` |
| `verified_at` | TIMESTAMP WITH TIME ZONE | YES |  |  |  | Thời điểm xác minh; NULL khi PENDING. | `verifiedAt` |
| `note` | TEXT | NO | `''` |  |  | Ghi chú xác minh. | `note` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_detections_annotated_reference_complete`: `(annotated_bucket IS NULL) = (annotated_object_key IS NULL)`
- `ck_detections_confidence_threshold_range`: `confidence_threshold > 0 AND confidence_threshold < 1`
- `ck_detections_detection_count_covers_pests`: `model_detection_count >= model_pest_count`
- `ck_detections_image_size_positive`: `image_size > 0`
- `ck_detections_iou_threshold_range`: `iou_threshold > 0 AND iou_threshold <= 1`
- `ck_detections_max_detections_positive`: `max_detections > 0`
- `ck_detections_model_pest_count_non_negative`: `model_pest_count >= 0`
- `ck_detections_model_sha256_format`: `model_sha256 ~ '^[0-9a-f]{64}$'`
- `ck_detections_target_class_id_non_negative`: `target_class_id >= 0`
- `ck_detections_timings_non_negative`: `queue_ms >= 0 AND inference_ms >= 0`
- `ck_detections_verified_at_matches_status`: `(verification_status = 'PENDING') = (verified_at IS NULL)`
- `ck_detections_verified_count_matches_status`: `(verification_status IN ('VERIFIED', 'ADJUSTED')) = (verified_count IS NOT NULL)`
- `ck_detections_verified_count_non_negative`: `verified_count >= 0`
- `uq_detections_annotated_bucket_annotated_object_key`: UNIQUE (annotated_bucket, annotated_object_key)
- `uq_detections_trap_image_id`: UNIQUE (trap_image_id)
- `ix_detections_verification_status`: `CREATE INDEX ix_detections_verification_status ON detections (verification_status)`

## `detection_boxes`

One detected (`MODEL`) or user-drawn (`MANUAL`) object.

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `detection_id` | BIGINT | NO |  | FK → detections.id (CASCADE) |  | Kết quả nhận diện. | — |
| `source` | VARCHAR(32) | NO |  |  | MODEL, MANUAL | MODEL (bất biến) hoặc MANUAL (người dùng vẽ). | `BoundingBox.source` |
| `class_id` | SMALLINT | NO |  |  |  | Class id. | — |
| `class_name` | VARCHAR(64) | NO |  |  |  | Tên class. | `BoundingBox.label` (ánh xạ hiển thị) |
| `confidence` | DOUBLE PRECISION | YES |  |  |  | Confidence model; NULL với MANUAL. | `BoundingBox.confidence` |
| `x1` | DOUBLE PRECISION | NO |  |  |  | Pixel trái. | `x = x1/width` |
| `y1` | DOUBLE PRECISION | NO |  |  |  | Pixel trên. | `y = y1/height` |
| `x2` | DOUBLE PRECISION | NO |  |  |  | Pixel phải. | `w = (x2-x1)/width` |
| `y2` | DOUBLE PRECISION | NO |  |  |  | Pixel dưới. | `h = (y2-y1)/height` |
| `rejected` | BOOLEAN | NO | `false` |  |  | Đánh dấu nhận diện sai khi xác minh. | `BoundingBox.rejected` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |

Constraints và indexes cấp bảng:

- `ck_detection_boxes_box_positive_size`: `x2 > x1 AND y2 > y1`
- `ck_detection_boxes_class_id_non_negative`: `class_id >= 0`
- `ck_detection_boxes_confidence_matches_source`: `(source = 'MODEL' AND confidence IS NOT NULL AND confidence BETWEEN 0 AND 1) OR (source = 'MANUAL' AND confidence IS NULL)`
- `ck_detection_boxes_origin_non_negative`: `x1 >= 0 AND y1 >= 0`
- `ix_detection_boxes_detection_id`: `CREATE INDEX ix_detection_boxes_detection_id ON detection_boxes (detection_id)`

## `alerts`

Alert raised for one observation (frontend `Alert`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã cảnh báo `CB-<năm>-<số>`. | `Alert.code` |
| `level` | VARCHAR(32) | NO |  |  | NORMAL, WATCH, WARNING, CRITICAL | Mức tại thời điểm phát sinh (snapshot). | `Alert.level` |
| `title` | VARCHAR(300) | NO |  |  |  | Tiêu đề (snapshot). | `Alert.title` |
| `message` | TEXT | NO |  |  |  | Nội dung (snapshot; không chỉ định thuốc BVTV). | `Alert.message` |
| `station_id` | BIGINT | NO |  | FK → stations.id (RESTRICT); FK → trap_sessions.station_id (RESTRICT) |  | Trạm. | `Alert.stationId` (farm/plot suy ra) |
| `trap_session_id` | BIGINT | NO |  | FK → trap_sessions.id (RESTRICT) |  | Phiên bẫy (cùng trạm). | `Alert.trapSessionId` |
| `detection_id` | BIGINT | NO |  | FK → detections.id (RESTRICT); UQ |  | Quan sát gây cảnh báo; duy nhất. | `Alert.detectionId`, `recordId` |
| `pest_count` | INTEGER | NO |  |  |  | Số rầy trên bẫy lúc phát sinh. | `Alert.pestCount` |
| `threshold_min_count` | INTEGER | NO |  |  |  | Ngưỡng tối thiểu của mức (snapshot). | — |
| `threshold_label` | VARCHAR(100) | NO |  |  |  | Nhãn ngưỡng (snapshot). | `Alert.thresholdLabel` |
| `status` | VARCHAR(32) | NO | `NEW` |  | NEW, ACKNOWLEDGED, IN_PROGRESS, RESOLVED | Trạng thái xử lý. | `Alert.status` |
| `assignee_id` | VARCHAR(64) | YES |  |  |  | Demo account phụ trách. | `Alert.assigneeId` |
| `acknowledged_at` | TIMESTAMP WITH TIME ZONE | YES |  |  |  | Thời điểm tiếp nhận. | — (lịch sử) |
| `resolved_at` | TIMESTAMP WITH TIME ZONE | YES |  |  |  | Thời điểm đóng; có khi RESOLVED. | `Alert.resolvedAt` |
| `resolution_note` | TEXT | YES |  |  |  | Kết quả xử lý; bắt buộc khi RESOLVED. | `Alert.resolutionNote` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_alerts_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_alerts_count_reaches_threshold`: `pest_count >= threshold_min_count`
- `ck_alerts_pest_count_non_negative`: `pest_count >= 0`
- `ck_alerts_resolution_note_required`: `status <> 'RESOLVED' OR length(btrim(coalesce(resolution_note, ''))) > 0`
- `ck_alerts_resolved_at_matches_status`: `(status = 'RESOLVED') = (resolved_at IS NOT NULL)`
- `ck_alerts_threshold_non_negative`: `threshold_min_count >= 0`
- `fk_alerts_trap_session_id_trap_sessions`: FOREIGN KEY (trap_session_id, station_id) → trap_sessions (id, station_id) ON DELETE RESTRICT
- `uq_alerts_code`: UNIQUE (code)
- `uq_alerts_detection_id`: UNIQUE (detection_id)
- `ix_alerts_station_id_created_at`: `CREATE INDEX ix_alerts_station_id_created_at ON alerts (station_id, created_at)`
- `ix_alerts_status`: `CREATE INDEX ix_alerts_status ON alerts (status)`
- `ix_alerts_trap_session_id`: `CREATE INDEX ix_alerts_trap_session_id ON alerts (trap_session_id)`

## `alert_events`

Append-only alert history entry (frontend `AlertHistoryEntry`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `alert_id` | BIGINT | NO |  | FK → alerts.id (CASCADE) |  | Cảnh báo. | — |
| `action` | VARCHAR(32) | NO |  |  | CREATED, ACKNOWLEDGED, ASSIGNED, STATUS_CHANGED, NOTE, ATTACHMENT, JOURNAL_LINKED, UPDATED | Hành động. | `AlertHistoryEntry.action` |
| `from_status` | VARCHAR(32) | YES |  |  | NEW, ACKNOWLEDGED, IN_PROGRESS, RESOLVED | Trạng thái trước. | `fromStatus` |
| `to_status` | VARCHAR(32) | YES |  |  | NEW, ACKNOWLEDGED, IN_PROGRESS, RESOLVED | Trạng thái sau. | `toStatus` |
| `actor_id` | VARCHAR(64) | YES |  |  |  | Demo account; NULL = hệ thống. | `byUserId` |
| `message` | TEXT | NO |  |  |  | Nội dung. | `message` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm. | `at` |

Constraints và indexes cấp bảng:

- `ix_alert_events_alert_id_created_at`: `CREATE INDEX ix_alert_events_alert_id_created_at ON alert_events (alert_id, created_at)`

## `journals`

Farm journal entry (frontend `FarmJournal`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã nhật ký `NK-<số>`. | `FarmJournal.code` |
| `title` | VARCHAR(300) | NO |  |  |  | Tiêu đề. | `title` |
| `type` | VARCHAR(32) | NO |  |  | FIELD_INSPECTION, PEST_INSPECTION, TRAP_REPLACEMENT, DEVICE_INSTALLATION, DEVICE_MAINTENANCE, PEST_CONTROL, PESTICIDE_RECORD, OTHER | Loại nhật ký. | `type` |
| `farm_id` | BIGINT | NO |  | FK → farms.id (RESTRICT); FK → plots.farm_id (RESTRICT); FK → stations.farm_id (RESTRICT) |  | Vườn. | `farmId` |
| `plot_id` | BIGINT | YES |  | FK → plots.id (RESTRICT) |  | Lô (thuộc vườn). | `plotId` |
| `station_id` | BIGINT | YES |  | FK → stations.id (RESTRICT); FK → trap_sessions.station_id (RESTRICT) |  | Trạm (thuộc vườn); bắt buộc với TRAP_REPLACEMENT. | `stationId` |
| `performed_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm thực hiện. | `performedAt` |
| `performed_by` | VARCHAR(200) | NO |  |  |  | Người thực hiện (văn bản tự do). | `performedBy` |
| `created_by` | VARCHAR(64) | NO |  |  |  | Demo account tạo. | `createdBy` |
| `content` | TEXT | NO | `''` |  |  | Nội dung. | `content` |
| `alert_id` | BIGINT | YES |  | FK → alerts.id (RESTRICT) |  | Cảnh báo liên quan. | `alertId` (và `Alert.journalIds` suy ra) |
| `outcome` | VARCHAR(32) | NO |  |  | COMPLETED, FOLLOW_UP, NOT_COMPLETED | Kết quả. | `outcome` |
| `result_note` | TEXT | NO | `''` |  |  | Ghi chú kết quả. | `resultNote` |
| `trap_session_id` | BIGINT | YES |  | FK → trap_sessions.id (RESTRICT); UQ |  | Phiên bẫy mới do nhật ký thay bẫy tạo; duy nhất. | `trapSessionId` (và `TrapSession.journalId` suy ra) |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm cập nhật gần nhất (UTC). | `updatedAt` |

Constraints và indexes cấp bảng:

- `ck_journals_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_journals_trap_replacement_has_station`: `type <> 'TRAP_REPLACEMENT' OR station_id IS NOT NULL`
- `ck_journals_trap_session_matches_type`: `(type = 'TRAP_REPLACEMENT') = (trap_session_id IS NOT NULL)`
- `fk_journals_plot_id_plots`: FOREIGN KEY (plot_id, farm_id) → plots (id, farm_id) ON DELETE RESTRICT
- `fk_journals_station_id_stations`: FOREIGN KEY (station_id, farm_id) → stations (id, farm_id) ON DELETE RESTRICT
- `fk_journals_trap_session_id_trap_sessions`: FOREIGN KEY (trap_session_id, station_id) → trap_sessions (id, station_id) ON DELETE RESTRICT
- `uq_journals_code`: UNIQUE (code)
- `uq_journals_trap_session_id`: UNIQUE (trap_session_id)
- `ix_journals_alert_id`: `CREATE INDEX ix_journals_alert_id ON journals (alert_id)`
- `ix_journals_farm_id_performed_at`: `CREATE INDEX ix_journals_farm_id_performed_at ON journals (farm_id, performed_at)`
- `ix_journals_station_id`: `CREATE INDEX ix_journals_station_id ON journals (station_id)`

## `attachments`

Image attached to exactly one alert or one journal; bytes live in MinIO.

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `alert_id` | BIGINT | YES |  | FK → alerts.id (RESTRICT) |  | Cảnh báo sở hữu (đúng một chủ). | `Alert.attachments[]` |
| `journal_id` | BIGINT | YES |  | FK → journals.id (CASCADE) |  | Nhật ký sở hữu (đúng một chủ). | `FarmJournal.attachments[]` |
| `original_filename` | VARCHAR(255) | NO |  |  |  | Tên tệp (hiển thị). | `AlertAttachment.name` |
| `bucket` | VARCHAR(63) | NO |  | UQ |  | Bucket MinIO. | — |
| `object_key` | VARCHAR(512) | NO |  | UQ |  | Object key do backend sinh. | `url` (URL ngắn hạn, thay `dataUrl`) |
| `content_type` | VARCHAR(32) | NO |  |  |  | MIME. | — |
| `size_bytes` | BIGINT | NO |  |  |  | Kích thước. | — |
| `sha256` | VARCHAR(64) | NO |  |  |  | SHA-256. | — |
| `uploaded_by` | VARCHAR(64) | NO |  |  |  | Demo account. | `uploadedBy` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tải lên. | `uploadedAt` |

Constraints và indexes cấp bảng:

- `ck_attachments_content_type_supported`: `content_type IN ('image/jpeg', 'image/png')`
- `ck_attachments_exactly_one_owner`: `num_nonnulls(alert_id, journal_id) = 1`
- `ck_attachments_sha256_format`: `sha256 ~ '^[0-9a-f]{64}$'`
- `ck_attachments_size_positive`: `size_bytes > 0`
- `uq_attachments_bucket_object_key`: UNIQUE (bucket, object_key)
- `ix_attachments_alert_id`: `CREATE INDEX ix_attachments_alert_id ON attachments (alert_id)`
- `ix_attachments_journal_id`: `CREATE INDEX ix_attachments_journal_id ON attachments (journal_id)`

## `reports`

Saved report definition (frontend `Report`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `code` | VARCHAR(32) | NO |  | UQ |  | Mã báo cáo `BC-<số>`. | `Report.code` |
| `title` | VARCHAR(300) | NO |  |  |  | Tiêu đề. | `Report.title` |
| `type` | VARCHAR(32) | NO |  |  | OVERVIEW, PEST_MONITORING, STATION_ACTIVITY, ALERTS, JOURNALS | Loại báo cáo. | `ReportParams.type` |
| `farm_id` | BIGINT | YES |  | FK → farms.id (RESTRICT) |  | Phạm vi vườn. | `ReportParams.farmId` |
| `plot_id` | BIGINT | YES |  | FK → plots.id (RESTRICT) |  | Phạm vi lô. | `ReportParams.plotId` |
| `station_id` | BIGINT | YES |  | FK → stations.id (RESTRICT) |  | Phạm vi trạm. | `ReportParams.stationId` |
| `period_from` | DATE | NO |  |  |  | Ngày bắt đầu (lịch Asia/Ho_Chi_Minh). | `ReportParams.from` |
| `period_to` | DATE | NO |  |  |  | Ngày kết thúc. | `ReportParams.to` |
| `created_by` | VARCHAR(64) | NO |  |  |  | Demo account. | `Report.createdBy` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |

Constraints và indexes cấp bảng:

- `ck_reports_code_format`: `code ~ '^[A-Z0-9][A-Z0-9._-]*$'`
- `ck_reports_period_ordered`: `period_from <= period_to`
- `uq_reports_code`: UNIQUE (code)
- `ix_reports_created_at`: `CREATE INDEX ix_reports_created_at ON reports (created_at)`
- `ix_reports_farm_id`: `CREATE INDEX ix_reports_farm_id ON reports (farm_id)`
- `ix_reports_plot_id`: `CREATE INDEX ix_reports_plot_id ON reports (plot_id)`
- `ix_reports_station_id`: `CREATE INDEX ix_reports_station_id ON reports (station_id)`

## `alert_thresholds`

Pest count at which a risk level starts (frontend `AlertThreshold`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `level` | VARCHAR(32) | NO |  | PK | NORMAL, WATCH, WARNING, CRITICAL | Mức rủi ro (khóa chính). Từ 27/12/2026 chỉ cấu hình NORMAL, WATCH, CRITICAL; dòng WARNING cũ bị bỏ qua và xóa khi lưu ngưỡng. | `AlertThreshold.level` |
| `label` | VARCHAR(100) | NO |  |  |  | Nhãn hiển thị. | `label` |
| `min_count` | INTEGER | NO |  |  |  | Số rầy/bẫy tối thiểu của mức; NORMAL = 0. | `minCount` |
| `description` | TEXT | NO | `''` |  |  | Mô tả. | `description` |
| `updated_by` | VARCHAR(64) | YES |  |  |  | Demo account cập nhật. | — |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm cập nhật. | `AppSettings.updatedAt` |

Constraints và indexes cấp bảng:

- `ck_alert_thresholds_min_count_non_negative`: `min_count >= 0`
- `ck_alert_thresholds_normal_starts_at_zero`: `level <> 'NORMAL' OR min_count = 0`

## `app_settings`

Single-row application settings (frontend `NotificationSettings` and `MonitoringScheduleSettings`). `id` is always 1.

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | SMALLINT | NO |  | PK |  | Luôn = 1 (một dòng). | — |
| `notify_in_app` | BOOLEAN | NO |  |  |  | Tạo thông báo trong ứng dụng. | `notifications.inApp` |
| `notify_email_simulated` | BOOLEAN | NO |  |  |  | Tùy chọn lưu trữ; không gửi email. | `notifications.emailSimulated` |
| `notify_sms_simulated` | BOOLEAN | NO |  |  |  | Tùy chọn lưu trữ; không gửi SMS. | `notifications.smsSimulated` |
| `min_alert_level` | VARCHAR(32) | NO |  |  | NORMAL, WATCH, WARNING, CRITICAL | Mức tối thiểu phát sinh cảnh báo (API chỉ nhận WATCH, CRITICAL từ 27/12/2026). | `notifications.minAlertLevel` |
| `daily_digest` | BOOLEAN | NO |  |  |  | Bật tóm tắt hằng ngày (chưa triển khai gửi). | `notifications.dailyDigest` |
| `digest_time` | TIME WITHOUT TIME ZONE | NO |  |  |  | Giờ tóm tắt. | `notifications.digestTime` |
| `default_capture_times` | TIME WITHOUT TIME ZONE[] | NO |  |  |  | Giờ chụp mặc định. | `schedule.defaultCaptureTimes` |
| `default_capture_frequency` | VARCHAR(32) | NO |  |  | DAILY, TWICE_DAILY, EVERY_6H, EVERY_12H | Tần suất mặc định. | `schedule.defaultFrequency` |
| `trap_replacement_days` | SMALLINT | NO |  |  |  | Chu kỳ thay bẫy (ngày). | `schedule.trapReplacementDays` |
| `sync_reminder_hours` | SMALLINT | NO |  |  |  | Nhắc đồng bộ (giờ). | `schedule.syncReminderHours` |
| `updated_by` | VARCHAR(64) | YES |  |  |  | Demo account. | — |
| `updated_at` | TIMESTAMP WITH TIME ZONE | NO |  |  |  | Thời điểm cập nhật. | `AppSettings.updatedAt` |

Constraints và indexes cấp bảng:

- `ck_app_settings_capture_times_present`: `cardinality(default_capture_times) >= 1`
- `ck_app_settings_single_row`: `id = 1`
- `ck_app_settings_sync_reminder_hours_positive`: `sync_reminder_hours > 0`
- `ck_app_settings_trap_replacement_days_positive`: `trap_replacement_days > 0`

## `notifications`

In-app notification (frontend `Notification`), visible to every demo account. Read state is kept per demo account in `notification_reads` (OD-09); the API derives the frontend `read` flag for the caller.

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `kind` | VARCHAR(32) | NO |  |  | ALERT, SYNC, DETECTION, JOURNAL, SYSTEM | Loại. | `Notification.kind` |
| `level` | VARCHAR(32) | YES |  |  | NORMAL, WATCH, WARNING, CRITICAL | Mức (với cảnh báo). | `level` |
| `title` | VARCHAR(300) | NO |  |  |  | Tiêu đề. | `title` |
| `message` | TEXT | NO |  |  |  | Nội dung. | `message` |
| `link` | VARCHAR(300) | YES |  |  |  | Route frontend tương đối. | `link` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |

Constraints và indexes cấp bảng:

- `ix_notifications_created_at`: `CREATE INDEX ix_notifications_created_at ON notifications (created_at)`

## `notification_reads`

One demo account has read one notification (OD-09). Rows belong to the notification and are removed with it (`CASCADE`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `notification_id` | BIGINT | NO |  | PK; FK → notifications.id (CASCADE) |  | Thông báo đã đọc (CASCADE khi xóa thông báo). | suy ra `Notification.read` |
| `actor_id` | VARCHAR(64) | NO |  | PK |  | Demo account đã đọc (OD-09). | — |
| `read_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm đánh dấu đã đọc. | — |

## `activities`

Append-only activity feed entry (frontend `Activity`). Activity rows never block deleting a farm or station (`SET NULL`).

| Column | Type | Null | Default | Key | Constraint | Ý nghĩa | Frontend |
|---|---|---|---|---|---|---|---|
| `id` | BIGINT IDENTITY | NO |  | PK |  | Khóa chính (identity). API trả dạng chuỗi số. | `id` |
| `kind` | VARCHAR(32) | NO |  |  | SYNC, DETECTION, ALERT, TRAP_REPLACEMENT, JOURNAL, MAINTENANCE, SYSTEM | Loại hoạt động. | `Activity.kind` |
| `title` | VARCHAR(300) | NO |  |  |  | Tiêu đề. | `title` |
| `description` | TEXT | NO | `''` |  |  | Mô tả. | `description` |
| `farm_id` | BIGINT | YES |  | FK → farms.id (SET NULL) |  | Vườn liên quan (SET NULL khi xóa). | `farmId` |
| `station_id` | BIGINT | YES |  | FK → stations.id (SET NULL) |  | Trạm liên quan (SET NULL khi xóa). | `stationId` |
| `link` | VARCHAR(300) | YES |  |  |  | Route frontend tương đối. | `link` |
| `actor_id` | VARCHAR(64) | YES |  |  |  | Demo account; NULL = hệ thống. | — |
| `actor_name` | VARCHAR(200) | NO |  |  |  | Tên hiển thị snapshot. | `actorName` |
| `created_at` | TIMESTAMP WITH TIME ZONE | NO | `now()` |  |  | Thời điểm tạo bản ghi (UTC, server). | `createdAt` |

Constraints và indexes cấp bảng:

- `ix_activities_created_at`: `CREATE INDEX ix_activities_created_at ON activities (created_at)`
- `ix_activities_farm_id_created_at`: `CREATE INDEX ix_activities_farm_id_created_at ON activities (farm_id, created_at)`
- `ix_activities_station_id`: `CREATE INDEX ix_activities_station_id ON activities (station_id)`
