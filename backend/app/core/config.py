"""Application Settings Configuration Module.

Loads and validates environment variables using Pydantic Settings.
"""

import os
from typing import List, Optional
from pathlib import Path
from ipaddress import ip_address
from urllib.parse import urlsplit
from pydantic import EmailStr, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Load the same project-level .env regardless of whether the API is launched
# from the repository root or from the backend directory. In containers,
# compose-provided environment variables remain authoritative.
_CONFIG_FILE = Path(__file__).resolve()
_REPOSITORY_ROOT = next(
    (parent for parent in _CONFIG_FILE.parents if (parent / "README.md").is_file()),
    _CONFIG_FILE.parents[2],
)


class Settings(BaseSettings):
    """Global configuration settings for the backend API and database."""

    # Project metadata
    PROJECT_NAME: str = "AI FAQ College Chat Bot"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    ADMIN_FRONTEND_URL: str = "http://localhost:3001"
    USER_FRONTEND_URL: str = "http://localhost:3000"
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
    ]

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug(cls, v):
        if v is None:
            return False
        if isinstance(v, str):
            val = v.strip().lower()
            if val in ("true", "1", "yes", "on", "dev", "development"):
                return True
            if val in ("false", "0", "no", "off", "prod", "production", "release"):
                return False
        return bool(v)

    @model_validator(mode="after")
    def validate_admin_frontend_url(self):
        raw_url = self.ADMIN_FRONTEND_URL.strip()
        parsed = urlsplit(raw_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or any(character.isspace() for character in raw_url)
            or "\\" in raw_url
        ):
            raise ValueError("ADMIN_FRONTEND_URL must be an absolute HTTP(S) URL without credentials, query, or fragment.")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("ADMIN_FRONTEND_URL contains an invalid port.") from exc

        hostname = parsed.hostname.rstrip(".").lower()
        is_loopback = hostname == "localhost" or hostname.endswith(".localhost")
        try:
            is_loopback = is_loopback or ip_address(hostname).is_loopback
        except ValueError:
            pass

        environment = self.ENVIRONMENT.strip().lower()
        is_local_environment = environment in {
            "development",
            "dev",
            "local",
            "test",
            "staging",
        }
        if is_loopback and not is_local_environment:
            raise ValueError("Localhost ADMIN_FRONTEND_URL is allowed only in development or test.")
        if parsed.scheme == "http" and not (is_loopback and is_local_environment):
            raise ValueError("HTTP ADMIN_FRONTEND_URL is allowed only for a development loopback host.")
        if environment in {"production", "prod"} and parsed.scheme != "https":
            raise ValueError("Production ADMIN_FRONTEND_URL must use HTTPS.")

        self.ADMIN_FRONTEND_URL = raw_url.rstrip("/")
        return self

    @model_validator(mode="after")
    def validate_user_frontend_url(self):
        raw_url = self.USER_FRONTEND_URL.strip()
        parsed = urlsplit(raw_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or any(character.isspace() for character in raw_url)
            or "\\" in raw_url
        ):
            raise ValueError(
                "USER_FRONTEND_URL must be an absolute HTTP(S) origin without credentials, path, query, or fragment."
            )
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("USER_FRONTEND_URL contains an invalid port.") from exc

        hostname = parsed.hostname.rstrip(".").lower()
        is_loopback = hostname == "localhost" or hostname.endswith(".localhost")
        try:
            is_loopback = is_loopback or ip_address(hostname).is_loopback
        except ValueError:
            pass

        environment = self.ENVIRONMENT.strip().lower()
        is_local_environment = environment in {
            "development",
            "dev",
            "local",
            "test",
            "staging",
        }
        if is_loopback and not is_local_environment:
            raise ValueError("Localhost USER_FRONTEND_URL is allowed only in development or test.")
        if parsed.scheme == "http" and not (is_loopback and is_local_environment):
            raise ValueError("HTTP USER_FRONTEND_URL is allowed only for a development loopback host.")
        if environment in {"production", "prod"} and parsed.scheme != "https":
            raise ValueError("Production USER_FRONTEND_URL must use HTTPS.")

        self.USER_FRONTEND_URL = raw_url.rstrip("/")
        return self

    @field_validator("SMTP_HOST", "SMTP_USERNAME", "SMTP_FROM_EMAIL", mode="before")
    @classmethod
    def normalize_optional_smtp_text(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("SMTP_PASSWORD", mode="before")
    @classmethod
    def normalize_optional_smtp_password(cls, value):
        return None if value == "" else value

    # Database Configuration (Supabase PostgreSQL + pgvector)
    DATABASE_URL: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/postgres",
        description="Admin async PostgreSQL URI (postgres/superuser) — used only for Alembic migrations and seed scripts. NOT used by the FastAPI runtime.",
    )
    DATABASE_APP_ROLE_URL: str = Field(
        default="postgresql+asyncpg://college_app_user:CHANGE_ME@localhost:5432/postgres",
        description="Least-privilege async PostgreSQL URI for the FastAPI runtime engine. Must connect as college_app_user (NOBYPASSRLS). RLS is enforced on all sessions from this engine.",
    )
    DATABASE_URL_SYNC: Optional[str] = Field(
        default=None,
        description="Optional non-production sync PostgreSQL URI for migration tooling. Production uses DATABASE_APP_ROLE_URL.",
    )

    # Supabase Cloud & Storage Configuration
    SUPABASE_URL: str = "https://placeholder-project.supabase.co"
    SUPABASE_ANON_KEY: str = "placeholder-anon-key"
    SUPABASE_SERVICE_ROLE_KEY: str = "placeholder-service-role-key"
    SUPABASE_STORAGE_BUCKET_DOCS: str = "college-documents"

    # Security & Authentication
    JWT_SECRET_KEY: str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    JWT_ALGORITHM: str = "HS256"
    RLS_CONTEXT_SECRET: Optional[SecretStr] = Field(
        default=None,
        description="Independent secret shared with the database to authenticate transaction-local RLS context.",
    )
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # SMTP email transport. Credentials are optional for trusted SMTP relays.
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: Optional[str] = None
    SMTP_PASSWORD: Optional[SecretStr] = None
    SMTP_FROM_EMAIL: Optional[EmailStr] = None
    SMTP_STARTTLS: bool = True
    SMTP_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=120)
    EMAIL_DELIVERY_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0, le=120)

    # Background Processing (Redis & Celery)
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"
    # Local execution, publication and the separately hosted worker are distinct
    # concerns. Keep the legacy switch as the local-worker switch.
    CELERY_WORKERS_ENABLED: bool = True
    CELERY_PUBLISHING_ENABLED: bool = True
    SEPARATE_WORKER_ENABLED: bool = True
    # Optional control-plane connection used by the API to wake the separate
    # Render Web Service that supervises Celery. It is deliberately opt-in so
    # local and existing deployments retain their current behavior.
    WORKER_WAKE_URL: Optional[str] = None
    WORKER_WAKE_SECRET: Optional[SecretStr] = None
    WORKER_HTTP_HOST: str = Field(
        default="127.0.0.1",
        description="Worker health server bind address; set by the container image for network health probes.",
    )
    WORKER_HTTP_PORT: int = Field(
        default_factory=lambda: int(os.getenv("PORT") or os.getenv("WORKER_HTTP_PORT") or "8000")
    )
    WORKER_SHUTDOWN_TIMEOUT_SECONDS: int = 30
    WORKER_STARTUP_GRACE_SECONDS: int = Field(default=45, ge=5, le=300)
    PDF_PROCESSING_TIMEOUT_SECONDS: float = Field(default=900, gt=0, le=3600)

    # AI Configuration
    AI_PROVIDER_CALLS_ENABLED: bool = True
    GEMINI_API_KEY: str = "placeholder-gemini-key"
    GEMINI_DEFAULT_MODEL: str = "gemini-3.5-flash"
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIMENSION: int = 768
    RAG_SIMILARITY_THRESHOLD: float = Field(default=0.35, ge=0.0, le=1.0)
    TESSERACT_CMD: Optional[str] = None
    TESSERACT_DEFAULT_LANG: str = "eng"

    SECONDARY_AI_ENABLED: bool = False
    SECONDARY_AI_PROVIDER: str = "openai"
    SECONDARY_AI_API_KEY: Optional[str] = None
    SECONDARY_AI_MODEL: str = "gpt-4o-mini"

    # Provider model priority lists (comma-separated)
    GEMINI_MODEL_PRIORITY: str = (
        "gemini-3.5-flash,"
        "gemini-3.5-flash-lite,"
        "gemini-3.8-flash,"
        "gemini-flash-latest,"
        "gemini-3.1-flash-lite"
    )
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_MODEL_PRIORITY: str = "gpt-4o-mini,gpt-4o,gpt-3.5-turbo"
    XKIRO_API_KEY: Optional[str] = None
    XKIRO_API_BASE_URL: str = "https://api.xkiro.com/v1"
    # xKiro requires catalog model IDs in vendor/model form. These defaults
    # were verified against its public model catalog on 2026-11-27.
    XKIRO_MODEL_PRIORITY: str = "openai/gpt-6.1-sol,openai/gpt-6.2-sol"

    # Failover / reliability
    AI_MAX_RETRIES: int = 3
    AI_TIMEOUT_SECONDS: int = 30
    AI_CIRCUIT_BREAKER_THRESHOLD: int = 5
    AI_COOLDOWN_SECONDS: int = 60
    AI_GENERAL_ANSWERING_ENABLED: bool = True
    # Feature flag: controls when new ENUM values (AI_GUIDANCE, OPENAI_UNVERIFIED,
    # XKIRO_UNVERIFIED) are written to the database. Set to True only after
    # 002_ai_failover_columns.sql has been confirmed applied to the database.
    # Default is False (safe pre-migration state — old ENUM values are used).
    AI_NEW_ENUM_ENABLED: bool = False

    @property
    def gemini_model_list(self) -> list:
        return [m.strip() for m in self.GEMINI_MODEL_PRIORITY.split(",") if m.strip()]

    @property
    def openai_model_list(self) -> list:
        return [m.strip() for m in self.OPENAI_MODEL_PRIORITY.split(",") if m.strip()]

    @property
    def xkiro_model_list(self) -> list:
        return [m.strip() for m in self.XKIRO_MODEL_PRIORITY.split(",") if m.strip()]

    # Monitoring & Telemetry (Sentry)
    SENTRY_DSN: Optional[str] = None
    SENTRY_TRACES_SAMPLE_RATE: float = 0.1

    @property
    def sync_database_url(self) -> str:
        """Return the sync URL, using the validated app role in production."""
        if self.ENVIRONMENT.strip().lower() in {"production", "prod"}:
            return self.app_role_sync_database_url
        if self.DATABASE_URL_SYNC:
            return self.DATABASE_URL_SYNC
        return self.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")

    @property
    def app_role_sync_database_url(self) -> str:
        """Return the synchronous version of the application-role URL."""
        return self.DATABASE_APP_ROLE_URL.replace("postgresql+asyncpg://", "postgresql://")

    @model_validator(mode="after")
    def validate_production_supabase_targets(self):
        if self.ENVIRONMENT.strip().lower() not in {"production", "prod"}:
            return self

        try:
            database_url = urlsplit(self.DATABASE_APP_ROLE_URL)
            database_host = (database_url.hostname or "").lower()
            database_username = database_url.username or ""
            storage_url = urlsplit(self.SUPABASE_URL)
            storage_host = (storage_url.hostname or "").lower()
        except ValueError as exc:
            raise ValueError("Production persistence URLs must be valid.") from exc

        storage_project = (
            storage_host[: -len(".supabase.co")]
            if storage_host.endswith(".supabase.co")
            else ""
        )
        if database_host.startswith("db.") and database_host.endswith(".supabase.co"):
            database_project = database_host[3 : -len(".supabase.co")]
        elif (
            database_host.endswith(".pooler.supabase.com")
            and database_host != "pooler.supabase.com"
            and database_username.startswith("college_app_user.")
        ):
            database_project = database_username[len("college_app_user.") :]
        else:
            database_project = ""

        valid_database = (
            database_url.scheme in {"postgresql", "postgresql+asyncpg"}
            and bool(database_project)
            and (
                database_username == "college_app_user"
                or database_username.startswith("college_app_user.")
            )
            and bool(database_url.password)
        )
        if not valid_database:
            raise ValueError(
                "Production DATABASE_APP_ROLE_URL must target hosted Supabase PostgreSQL "
                "using the college_app_user role."
            )

        if (
            storage_url.scheme != "https"
            or not storage_host.endswith(".supabase.co")
            or storage_host == "supabase.co"
            or storage_host.startswith("placeholder")
            or not self.SUPABASE_SERVICE_ROLE_KEY.strip()
            or self.SUPABASE_SERVICE_ROLE_KEY.lower().startswith("placeholder")
            or not self.SUPABASE_STORAGE_BUCKET_DOCS.strip()
        ):
            raise ValueError(
                "Production Supabase Storage URL, service role key, and bucket must be configured."
            )

        if database_project != storage_project:
            raise ValueError(
                "Production PostgreSQL and Storage must target the same Supabase project."
            )

        return self

    @model_validator(mode="after")
    def validate_production_runtime_requirements(self):
        if self.ENVIRONMENT.strip().lower() not in {"production", "prod"}:
            return self

        if (
            len(self.JWT_SECRET_KEY.strip()) < 64
            or self.JWT_SECRET_KEY
            == "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        ):
            raise ValueError(
                "Production JWT_SECRET_KEY must be configured with at least 64 non-default characters."
            )

        rls_secret = (
            self.RLS_CONTEXT_SECRET.get_secret_value()
            if self.RLS_CONTEXT_SECRET
            else ""
        )
        try:
            decoded_rls_secret = bytes.fromhex(rls_secret)
        except ValueError as exc:
            raise ValueError(
                "Production RLS_CONTEXT_SECRET must be 64 hexadecimal characters."
            ) from exc
        if len(decoded_rls_secret) != 32:
            raise ValueError(
                "Production RLS_CONTEXT_SECRET must encode exactly 32 random bytes."
            )

        frontend_origins = [origin.strip().rstrip("/") for origin in self.BACKEND_CORS_ORIGINS]
        if len(frontend_origins) != 2 or len(set(frontend_origins)) != 2:
            raise ValueError(
                "Production BACKEND_CORS_ORIGINS must contain exactly the two frontend origins."
            )
        for origin in frontend_origins:
            parsed_origin = urlsplit(origin)
            if (
                parsed_origin.scheme != "https"
                or not parsed_origin.hostname
                or parsed_origin.username
                or parsed_origin.password
                or parsed_origin.path
                or parsed_origin.query
                or parsed_origin.fragment
                or "*" in origin
            ):
                raise ValueError(
                    "Production BACKEND_CORS_ORIGINS must contain only exact HTTPS origins."
                )
        self.BACKEND_CORS_ORIGINS = frontend_origins
        frontend_urls = {self.ADMIN_FRONTEND_URL, self.USER_FRONTEND_URL}
        if len(frontend_urls) != 2 or frontend_urls != set(frontend_origins):
            raise ValueError(
                "Production ADMIN_FRONTEND_URL and USER_FRONTEND_URL must exactly match the two CORS frontend origins."
            )

        for variable_name, redis_url in (
            ("REDIS_URL", self.REDIS_URL),
            ("CELERY_BROKER_URL", self.CELERY_BROKER_URL),
        ):
            try:
                parsed_redis_url = urlsplit(redis_url)
            except ValueError as exc:
                raise ValueError(
                    f"Production {variable_name} must be a valid TLS-protected Redis URL."
                ) from exc
            hostname = (parsed_redis_url.hostname or "").lower()
            if (
                parsed_redis_url.scheme != "rediss"
                or not hostname
                or hostname in {"localhost", "127.0.0.1", "::1"}
                or not parsed_redis_url.password
            ):
                raise ValueError(
                    f"Production {variable_name} must use an authenticated rediss:// endpoint."
                )

        provider_keys = (
            self.GEMINI_API_KEY,
            self.OPENAI_API_KEY or "",
            self.XKIRO_API_KEY or "",
            self.SECONDARY_AI_API_KEY or "",
        )
        if self.AI_PROVIDER_CALLS_ENABLED and not any(
            key.strip() and not key.strip().lower().startswith("placeholder")
            for key in provider_keys
        ):
            raise ValueError(
                "Production AI_PROVIDER_CALLS_ENABLED requires at least one configured provider key."
            )

        return self

    @model_validator(mode="after")
    def validate_isolated_test_database_targets(self):
        environment = self.ENVIRONMENT.strip().lower()
        if not self.AI_PROVIDER_CALLS_ENABLED and environment != "test":
            raise ValueError("AI provider calls may be disabled only in the isolated test environment.")
        if environment != "test":
            return self

        def parse_test_url(value: Optional[str]):
            try:
                parsed = urlsplit(value or "")
                port = parsed.port
            except ValueError as exc:
                raise ValueError(
                    "Test database URLs must target the isolated application database."
                ) from exc

            if (
                parsed.scheme not in {"postgresql", "postgresql+asyncpg"}
                or parsed.hostname != "127.0.0.1"
                or port != 54322
                or parsed.path.lstrip("/") != "postgres"
                or parsed.username != "college_app_user"
                or not parsed.password
                or parsed.query
                or parsed.fragment
                or "," in parsed.netloc
            ):
                raise ValueError(
                    "Test database URLs must target 127.0.0.1:54322/postgres "
                    "using college_app_user."
                )
            return parsed

        database_url = parse_test_url(self.DATABASE_URL)
        app_role_url = parse_test_url(self.DATABASE_APP_ROLE_URL)
        if database_url.password != app_role_url.password:
            raise ValueError(
                "Test database URLs must use the same isolated application credentials."
            )

        if self.DATABASE_URL_SYNC:
            sync_url = parse_test_url(self.DATABASE_URL_SYNC)
            if sync_url.password != app_role_url.password:
                raise ValueError(
                    "The synchronous test database URL must use the isolated application credentials."
                )

        return self

    # Test mode is selected from the process environment before dotenv loading;
    # inherited database variables are then rejected by the validator above.
    model_config = SettingsConfigDict(
        env_file=(
            _REPOSITORY_ROOT / ".env.test"
            if os.environ.get("ENVIRONMENT", "").strip().lower() == "test"
            else _REPOSITORY_ROOT / ".env"
        ),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


# Instantiate singleton settings
settings = Settings()

