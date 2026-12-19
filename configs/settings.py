"""Application settings for the AgriGuard AI backend (Pydantic Settings v2).

Importing this module has no side effects: it does not read the environment,
open network connections or load models. Settings are created on first use by
``get_settings()`` (cached) and can be reset in tests with
``get_settings.cache_clear()`` or replaced by passing a ``Settings`` instance
to the application factory.

Values come from environment variables and, for local development, from the
project's ``.env`` file. Environment variables always win over ``.env``.
"""

from __future__ import annotations

import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

AppEnv = Literal["development", "test", "demo", "production"]
LogLevel = Literal["TRACE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,"
    "http://localhost:4173,http://127.0.0.1:4173,"
    "https://agriguard-ai.agriguard.workers.dev"
)

# S3 bucket naming rules (lowercase letters, digits, dots, hyphens; 3-63 chars).
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
# host[:port] without scheme, path, credentials or query.
_ENDPOINT_RE = re.compile(r"^[A-Za-z0-9.-]+(:[0-9]{1,5})?$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# SHA-256 of models/yolo/v3/best.pt approved by the Project Owner (AGENTS.md section 14).
# The inference engine refuses to load a checkpoint whose digest differs.
APPROVED_MODEL_SHA256 = "eb51ae3ac40b2b6f7d600a84f4396303b13a3572f573a6b7174fef674bd2f59c"
_PLACEHOLDER_PREFIXES = ("change", "changeme", "change_me", "<", "your_", "your-", "xxx")


def _is_placeholder(value: str) -> bool:
    normalized = value.strip().lower()
    return not normalized or normalized.startswith(_PLACEHOLDER_PREFIXES)


def _split_csv(value: Any) -> Any:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


def _validate_endpoint(value: str, field_name: str) -> str:
    value = value.strip()
    if not _ENDPOINT_RE.fullmatch(value):
        raise ValueError(f"{field_name} must be host[:port] without scheme or path")
    _, _, port = value.partition(":")
    if port and not 1 <= int(port) <= 65535:
        raise ValueError(f"{field_name} port must be between 1 and 65535")
    return value


class Settings(BaseSettings):
    """Typed configuration. Secrets are ``SecretStr`` and never appear in repr."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        # Validation errors must not echo raw input (it may contain credentials).
        hide_input_in_errors=True,
    )

    # ------------------------------------------------------------------
    # Application
    # ------------------------------------------------------------------
    APP_NAME: str = Field(default="AgriGuard AI", min_length=1, max_length=100)
    APP_VERSION: str = Field(default="0.1.0", min_length=1, max_length=50)
    APP_ENV: AppEnv = "development"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = Field(default=8000, ge=1, le=65535)
    API_V1_PREFIX: str = "/api/v1"
    # Swagger UI, ReDoc and /openapi.json. Unset: enabled except in production.
    API_DOCS_ENABLED: bool | None = None
    DEBUG: bool = False
    TIMEZONE: str = "Asia/Ho_Chi_Minh"

    # ------------------------------------------------------------------
    # PostgreSQL
    # ------------------------------------------------------------------
    DB_HOST: str = Field(min_length=1)
    DB_PORT: int = Field(default=5432, ge=1, le=65535)
    DB_NAME: str = Field(min_length=1, max_length=63)
    DB_USER: str = Field(min_length=1, max_length=63)
    DB_PASSWORD: SecretStr
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=5, ge=0, le=50)
    DB_POOL_TIMEOUT: float = Field(default=10.0, gt=0, le=120)
    DB_POOL_RECYCLE: int = Field(default=1800, ge=60, le=86400)
    DB_CONNECT_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=60)
    DB_HEALTH_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=30)
    DB_ECHO: bool = False

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    CORS_ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: _split_csv(DEFAULT_CORS_ORIGINS)
    )
    CORS_ALLOW_CREDENTIALS: bool = False
    CORS_ALLOWED_METHODS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    )
    CORS_ALLOWED_HEADERS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["Authorization", "Content-Type", "Accept", "X-Request-ID"]
    )

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------
    LOG_LEVEL: LogLevel = "INFO"
    LOG_COLORIZE: bool = True
    LOG_JSON: bool = False

    # ------------------------------------------------------------------
    # Demo Authentication (BE-06; ADR-012, ADR-028). Three preconfigured
    # accounts (ADMIN, FARMER, TECHNICIAN); opaque tokens in process memory.
    # Passwords come only from the environment; never from source code.
    # ------------------------------------------------------------------
    AUTH_MODE: Literal["demo"] = "demo"
    DEMO_AUTH_ENABLED: bool = False
    # Historical demo observations (BE-10A.1): the detection form may record an
    # observation at any past moment chosen by the user; a CLOSED trap session
    # marked DEMO_HISTORICAL is created when none holds that moment. Off by
    # default; never allowed when APP_ENV=production (docs/api/DETECTION_WORKFLOW.md).
    DEMO_HISTORICAL_OBSERVATIONS_ENABLED: bool = False
    # Session lifetime without / with "remember me" (absolute, not sliding).
    DEMO_AUTH_SESSION_TTL_SECONDS: int = Field(default=86400, ge=300, le=7 * 86400)
    DEMO_AUTH_REMEMBER_TTL_SECONDS: int = Field(default=7 * 86400, ge=300, le=30 * 86400)
    DEMO_AUTH_MAX_SESSIONS: int = Field(default=200, ge=1, le=10000)
    # Failed logins allowed per (client address, identifier) within the window.
    DEMO_AUTH_LOGIN_MAX_FAILURES: int = Field(default=5, ge=1, le=100)
    DEMO_AUTH_LOGIN_WINDOW_SECONDS: int = Field(default=300, ge=10, le=86400)
    DEMO_ADMIN_EMAIL: str = Field(default="admin@agriguard.demo", min_length=3, max_length=254)
    DEMO_ADMIN_PASSWORD: SecretStr | None = None
    DEMO_FARMER_EMAIL: str = Field(default="farmer@agriguard.demo", min_length=3, max_length=254)
    DEMO_FARMER_PASSWORD: SecretStr | None = None
    DEMO_TECHNICIAN_EMAIL: str = Field(
        default="technician@agriguard.demo", min_length=3, max_length=254
    )
    DEMO_TECHNICIAN_PASSWORD: SecretStr | None = None

    # ------------------------------------------------------------------
    # MinIO object storage
    # ------------------------------------------------------------------
    MINIO_ENDPOINT: str = Field(min_length=1)
    MINIO_ACCESS_KEY: SecretStr
    MINIO_SECRET_KEY: SecretStr
    MINIO_SECURE: bool = False
    MINIO_REGION: str = Field(default="us-east-1", min_length=1, max_length=64)
    MINIO_BUCKET_ORIGINALS: str = "agriguard-originals"
    MINIO_BUCKET_DETECTIONS: str = "agriguard-detections"
    MINIO_BUCKET_REPORTS: str = "agriguard-reports"
    MINIO_PUBLIC_ENDPOINT: str | None = None
    MINIO_PUBLIC_SECURE: bool = False
    MINIO_PRESIGNED_URL_TTL_SECONDS: int = Field(default=3600, ge=60, le=7 * 86400)
    MINIO_CONNECT_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=60)
    MINIO_READ_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=600)
    MINIO_HEALTH_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=30)
    MINIO_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    MINIO_MAX_CONCURRENCY: int = Field(default=8, ge=1, le=64)

    # ------------------------------------------------------------------
    # Image access (BE-07, OD-10): browsers load images through the backend
    # proxy ``GET {API_V1_PREFIX}/images/{token}`` with a short-lived HMAC token.
    # PUBLIC_BASE_URL is the backend origin the browser uses (never taken from
    # the Host / X-Forwarded-Host headers). IMAGE_URL_SECRET signs the tokens:
    # its own random value, never a database, MinIO or demo account secret.
    # ------------------------------------------------------------------
    PUBLIC_BASE_URL: str = "http://127.0.0.1:8000"
    IMAGE_URL_SECRET: SecretStr | None = None
    IMAGE_URL_TTL_SECONDS: int = Field(default=900, ge=60, le=3600)

    # ------------------------------------------------------------------
    # Upload limits (detection upload, BE-07)
    # ------------------------------------------------------------------
    MAX_UPLOAD_SIZE_MB: int = Field(default=10, ge=1, le=100)
    MAX_IMAGE_WIDTH: int = Field(default=8000, ge=64, le=20000)
    MAX_IMAGE_HEIGHT: int = Field(default=8000, ge=64, le=20000)

    # ------------------------------------------------------------------
    # AI inference (BE-04 engine, wired into the application lifespan at BE-07;
    # functional tests only, not benchmarked). AI_ENABLED=true loads the
    # checkpoint once at startup; false: detection analyze answers 503 AI_DISABLED.
    # ------------------------------------------------------------------
    AI_ENABLED: bool = False
    # Fixed by configuration only (never from user input); relative to the project root.
    AI_MODEL_PATH: str = "models/yolo/v3/best.pt"
    # Empty means the approved digest. The checkpoint is never loaded on mismatch.
    AI_MODEL_SHA256: str = APPROVED_MODEL_SHA256
    AI_DEVICE: Literal["cpu", "cuda", "mps"] = "cpu"
    AI_IMAGE_SIZE: int = Field(default=640, ge=32, le=4096)
    AI_CONFIDENCE_THRESHOLD: float = Field(default=0.25, gt=0.0, lt=1.0)
    # One shared model instance runs one inference at a time (Ultralytics models
    # are not safe for concurrent calls), so only 1 is supported.
    AI_MAX_CONCURRENCY: int = Field(default=1, ge=1, le=1)
    # Requests allowed to wait for the model; beyond that, fail fast (busy).
    AI_MAX_PENDING_REQUESTS: int = Field(default=4, ge=0, le=64)
    # Total time a caller waits (queue + inference). The running inference is
    # not interrupted: it finishes in its worker thread and keeps the slot.
    AI_INFERENCE_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=600)

    # ------------------------------------------------------------------
    # Field validators
    # ------------------------------------------------------------------
    @field_validator("APP_ENV", "LOG_LEVEL", "AI_DEVICE", "AUTH_MODE", mode="before")
    @classmethod
    def _normalize_choice(cls, value: Any, info: Any) -> Any:
        if not isinstance(value, str):
            return value
        value = value.strip()
        return value.upper() if info.field_name == "LOG_LEVEL" else value.lower()

    @field_validator(
        "CORS_ALLOWED_ORIGINS", "CORS_ALLOWED_METHODS", "CORS_ALLOWED_HEADERS", mode="before"
    )
    @classmethod
    def _parse_csv(cls, value: Any) -> Any:
        return _split_csv(value)

    @field_validator("API_V1_PREFIX")
    @classmethod
    def _validate_prefix(cls, value: str) -> str:
        if not re.fullmatch(r"/[a-z0-9/_-]*[a-z0-9]", value):
            raise ValueError("API_V1_PREFIX must start with '/' and not end with '/'")
        return value

    @field_validator("TIMEZONE")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("TIMEZONE must be a valid IANA timezone") from exc
        return value

    @field_validator("CORS_ALLOWED_ORIGINS")
    @classmethod
    def _validate_origins(cls, value: list[str]) -> list[str]:
        origins: list[str] = []
        for origin in value:
            if origin == "*":
                raise ValueError("CORS_ALLOWED_ORIGINS must list explicit origins; '*' is refused")
            parts = urlsplit(origin)
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
                or parts.username
            ):
                raise ValueError("CORS_ALLOWED_ORIGINS entries must be scheme://host[:port]")
            normalized = origin.rstrip("/")
            if normalized not in origins:
                origins.append(normalized)
        return origins

    @field_validator("CORS_ALLOWED_METHODS")
    @classmethod
    def _validate_methods(cls, value: list[str]) -> list[str]:
        allowed = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
        methods = [item.upper() for item in value]
        if "*" in methods or not set(methods) <= allowed:
            raise ValueError(f"CORS_ALLOWED_METHODS must be a subset of {sorted(allowed)}")
        return methods

    @field_validator("CORS_ALLOWED_HEADERS")
    @classmethod
    def _validate_headers(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS_ALLOWED_HEADERS must list explicit headers")
        return value

    @field_validator("MINIO_ENDPOINT")
    @classmethod
    def _validate_minio_endpoint(cls, value: str) -> str:
        return _validate_endpoint(value, "MINIO_ENDPOINT")

    @field_validator(
        "MINIO_PUBLIC_ENDPOINT",
        "API_DOCS_ENABLED",
        "DEMO_ADMIN_PASSWORD",
        "DEMO_FARMER_PASSWORD",
        "DEMO_TECHNICIAN_PASSWORD",
        "IMAGE_URL_SECRET",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("MINIO_PUBLIC_ENDPOINT")
    @classmethod
    def _validate_public_endpoint(cls, value: str | None) -> str | None:
        return None if value is None else _validate_endpoint(value, "MINIO_PUBLIC_ENDPOINT")

    @field_validator("PUBLIC_BASE_URL")
    @classmethod
    def _validate_public_base_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.query
            or parts.fragment
            or parts.username
            or parts.password
        ):
            raise ValueError("PUBLIC_BASE_URL must be http(s)://host[:port][/path]")
        return value.strip().rstrip("/")

    @field_validator("MINIO_BUCKET_ORIGINALS", "MINIO_BUCKET_DETECTIONS", "MINIO_BUCKET_REPORTS")
    @classmethod
    def _validate_bucket(cls, value: str) -> str:
        if not _BUCKET_RE.fullmatch(value) or ".." in value or ".-" in value or "-." in value:
            raise ValueError("bucket name must follow S3 naming rules (3-63 chars, lowercase)")
        try:
            ipaddress.ip_address(value)
        except ValueError:
            return value
        raise ValueError("bucket name must not be formatted as an IP address")

    @field_validator("AI_MODEL_SHA256", mode="before")
    @classmethod
    def _normalize_sha(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().lower()
            return value or APPROVED_MODEL_SHA256
        return value

    @field_validator("AI_MODEL_SHA256")
    @classmethod
    def _validate_sha(cls, value: str) -> str:
        if not _SHA256_RE.fullmatch(value):
            raise ValueError("AI_MODEL_SHA256 must be 64 lowercase hex characters")
        return value

    # ------------------------------------------------------------------
    # Cross-field validation
    # ------------------------------------------------------------------
    @model_validator(mode="after")
    def _validate_consistency(self) -> Self:
        errors: list[str] = []
        buckets = [
            self.MINIO_BUCKET_ORIGINALS,
            self.MINIO_BUCKET_DETECTIONS,
            self.MINIO_BUCKET_REPORTS,
        ]
        if len(set(buckets)) != len(buckets):
            errors.append("MINIO_BUCKET_* names must be distinct")
        if self.DB_PASSWORD.get_secret_value() == "":
            errors.append("DB_PASSWORD must not be empty")
        if (
            not self.MINIO_ACCESS_KEY.get_secret_value()
            or not self.MINIO_SECRET_KEY.get_secret_value()
        ):
            errors.append("MINIO_ACCESS_KEY and MINIO_SECRET_KEY must not be empty")
        if self.APP_ENV in ("demo", "production"):
            for name, secret in (
                ("DB_PASSWORD", self.DB_PASSWORD),
                ("MINIO_SECRET_KEY", self.MINIO_SECRET_KEY),
            ):
                if (
                    _is_placeholder(secret.get_secret_value())
                    or len(secret.get_secret_value()) < 12
                ):
                    errors.append(f"{name} must be a non-placeholder secret of 12+ characters")
            if self.DEBUG:
                errors.append("DEBUG must be false when APP_ENV is demo or production")
        if self.APP_ENV == "production" and self.DEMO_AUTH_ENABLED:
            errors.append("Demo Authentication must not be enabled when APP_ENV=production")
        if self.APP_ENV == "production" and self.DEMO_HISTORICAL_OBSERVATIONS_ENABLED:
            errors.append(
                "DEMO_HISTORICAL_OBSERVATIONS_ENABLED must not be enabled when APP_ENV=production"
            )
        if self.DEMO_AUTH_ENABLED:
            errors.extend(self._demo_account_errors())
        if self.DEMO_AUTH_REMEMBER_TTL_SECONDS < self.DEMO_AUTH_SESSION_TTL_SECONDS:
            errors.append("DEMO_AUTH_REMEMBER_TTL_SECONDS must be >= DEMO_AUTH_SESSION_TTL_SECONDS")
        if self.DEMO_AUTH_ENABLED:
            errors.extend(self._image_secret_errors())
        if self.APP_ENV == "production" and not self.PUBLIC_BASE_URL.startswith("https://"):
            errors.append("PUBLIC_BASE_URL must use https when APP_ENV=production")
        if self.CORS_ALLOW_CREDENTIALS and not self.CORS_ALLOWED_ORIGINS:
            errors.append("CORS_ALLOW_CREDENTIALS requires explicit CORS_ALLOWED_ORIGINS")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def _demo_account_errors(self) -> list[str]:
        """Every demo account needs its own non-placeholder password (8+ characters,
        12+ when APP_ENV=demo) and a distinct login e-mail. Messages never contain
        the password values."""
        errors: list[str] = []
        minimum = 12 if self.APP_ENV == "demo" else 8
        passwords: list[str] = []
        for role, password in self.demo_account_passwords().items():
            name = f"DEMO_{role}_PASSWORD"
            if password is None:
                errors.append(f"{name} is required when DEMO_AUTH_ENABLED=true")
                continue
            value = password.get_secret_value()
            if _is_placeholder(value) or len(value) < minimum:
                errors.append(f"{name} must be a non-placeholder secret of {minimum}+ characters")
            passwords.append(value)
        if len(set(passwords)) != len(passwords):
            errors.append("DEMO_*_PASSWORD values must be distinct")
        emails = [email.strip().lower() for email in self.demo_account_emails().values()]
        if len(set(emails)) != len(emails):
            errors.append("DEMO_*_EMAIL values must be distinct")
        return errors

    def _image_secret_errors(self) -> list[str]:
        """The image URL secret is required with demo authentication (every image
        endpoint needs a login) and must be its own strong random value."""
        if self.IMAGE_URL_SECRET is None:
            return ["IMAGE_URL_SECRET is required when DEMO_AUTH_ENABLED=true"]
        value = self.IMAGE_URL_SECRET.get_secret_value()
        if _is_placeholder(value) or len(value) < 32:
            return ["IMAGE_URL_SECRET must be a non-placeholder random secret of 32+ characters"]
        others = [
            self.DB_PASSWORD,
            self.MINIO_ACCESS_KEY,
            self.MINIO_SECRET_KEY,
            *(p for p in self.demo_account_passwords().values() if p is not None),
        ]
        if any(value == other.get_secret_value() for other in others):
            return ["IMAGE_URL_SECRET must differ from every database, MinIO and demo secret"]
        return []

    # ------------------------------------------------------------------
    # Derived values (pure; no I/O)
    # ------------------------------------------------------------------
    def demo_account_emails(self) -> dict[str, str]:
        """Login e-mail per role code (ADMIN, FARMER, TECHNICIAN)."""
        return {
            "ADMIN": self.DEMO_ADMIN_EMAIL,
            "FARMER": self.DEMO_FARMER_EMAIL,
            "TECHNICIAN": self.DEMO_TECHNICIAN_EMAIL,
        }

    def demo_account_passwords(self) -> dict[str, SecretStr | None]:
        """Configured password per role code; ``None`` when not set."""
        return {
            "ADMIN": self.DEMO_ADMIN_PASSWORD,
            "FARMER": self.DEMO_FARMER_PASSWORD,
            "TECHNICIAN": self.DEMO_TECHNICIAN_PASSWORD,
        }

    def database_url(self) -> URL:
        """SQLAlchemy URL for asyncpg. Credentials are escaped by ``URL.create``."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.DB_USER,
            password=self.DB_PASSWORD.get_secret_value(),
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
        )

    def database_url_masked(self) -> str:
        """Database URL safe for logs (password hidden)."""
        return self.database_url().render_as_string(hide_password=True)

    def database_target(self) -> str:
        """``host:port/database`` for logs (no user name, no password)."""
        return f"{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

    def required_buckets(self) -> tuple[str, ...]:
        return (
            self.MINIO_BUCKET_ORIGINALS,
            self.MINIO_BUCKET_DETECTIONS,
            self.MINIO_BUCKET_REPORTS,
        )

    def ai_model_path(self) -> Path:
        """Absolute checkpoint path; a relative AI_MODEL_PATH is resolved from the project root."""
        path = Path(self.AI_MODEL_PATH).expanduser()
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def max_upload_size_bytes(self) -> int:
        return self.MAX_UPLOAD_SIZE_MB * 1024 * 1024

    @property
    def docs_enabled(self) -> bool:
        if self.API_DOCS_ENABLED is not None:
            return self.API_DOCS_ENABLED
        return self.APP_ENV != "production"

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, created on first use. Reset with ``cache_clear()``."""
    # Required fields come from the environment / .env, not from arguments.
    return Settings()
