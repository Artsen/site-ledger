from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OBSERVABILITY_ABSOLUTE_PAGE_LIMIT = 250
CRUX_OFFICIAL_QUERIES_PER_MINUTE = 150


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SCANNER_")

    database_url: str = "sqlite:///../data/scanner.db"
    html_storage_root: Path = Path("../data/html")
    ai_document_storage_root: Path = Path("../data/ai-documents")
    rendered_artifact_storage_root: Path = Path("../data/rendered")
    performance_payload_storage_root: Path = Path("../data/performance")
    accessibility_payload_storage_root: Path = Path("../data/accessibility")
    accessibility_default_page_limit: int = 50
    accessibility_hard_page_limit: int = 250
    accessibility_max_audit_count: int = 500
    accessibility_max_payload_bytes: int = 12 * 1024 * 1024
    google_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("SITE_LEDGER_GOOGLE_API_KEY", "SCANNER_GOOGLE_API_KEY"),
    )
    performance_provider_timeout_seconds: float = 90.0
    performance_provider_max_response_bytes: int = 12 * 1024 * 1024
    performance_provider_max_attempts: int = 3
    performance_default_page_limit: int = 50
    performance_hard_page_limit: int = 250
    performance_max_provider_requests: int = 1002
    performance_crux_queries_per_minute: int = 120
    crawler_user_agent: str = "WebsiteScanner/0.1"
    collection_blocked_query_keys: frozenset[str] = frozenset()
    collection_blocked_path_segments: frozenset[str] = frozenset()
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:5173", "http://localhost:5173"]
    )
    job_worker_concurrency: int = 1
    job_poll_interval_seconds: float = 1.0
    job_worker_heartbeat_seconds: float = 5.0
    job_lease_seconds: float = 30.0
    job_worker_offline_seconds: float = 20.0
    job_graceful_shutdown_seconds: float = 10.0
    job_progress_min_interval_seconds: float = 1.0
    job_event_limit_per_job: int = 500
    sqlite_busy_timeout_ms: int = 5000

    @field_validator("collection_blocked_query_keys")
    @classmethod
    def normalize_query_keys(cls, keys: frozenset[str]) -> frozenset[str]:
        return frozenset(key.casefold().replace("_", "-") for key in keys)

    @field_validator("collection_blocked_path_segments")
    @classmethod
    def normalize_path_segments(cls, segments: frozenset[str]) -> frozenset[str]:
        return frozenset(segment.casefold() for segment in segments)

    @model_validator(mode="after")
    def validate_job_settings(self) -> "Settings":
        if self.job_worker_concurrency < 1:
            raise ValueError("JOB_WORKER_CONCURRENCY must be at least 1.")
        if self.job_poll_interval_seconds <= 0:
            raise ValueError("JOB_POLL_INTERVAL_SECONDS must be positive.")
        if self.job_worker_heartbeat_seconds <= 0:
            raise ValueError("JOB_WORKER_HEARTBEAT_SECONDS must be positive.")
        if self.job_lease_seconds <= self.job_worker_heartbeat_seconds:
            raise ValueError("JOB_LEASE_SECONDS must be greater than worker heartbeat seconds.")
        if self.job_worker_offline_seconds <= self.job_worker_heartbeat_seconds:
            raise ValueError(
                "JOB_WORKER_OFFLINE_SECONDS must be greater than worker heartbeat seconds."
            )
        if self.job_graceful_shutdown_seconds <= 0:
            raise ValueError("JOB_GRACEFUL_SHUTDOWN_SECONDS must be positive.")
        if self.job_progress_min_interval_seconds < 0:
            raise ValueError("JOB_PROGRESS_MIN_INTERVAL_SECONDS cannot be negative.")
        if self.job_event_limit_per_job < 1:
            raise ValueError("JOB_EVENT_LIMIT_PER_JOB must be positive.")
        if self.performance_provider_timeout_seconds <= 0:
            raise ValueError("PERFORMANCE_PROVIDER_TIMEOUT_SECONDS must be positive.")
        if self.performance_provider_max_response_bytes < 1:
            raise ValueError("PERFORMANCE_PROVIDER_MAX_RESPONSE_BYTES must be positive.")
        if self.performance_provider_max_attempts < 1:
            raise ValueError("PERFORMANCE_PROVIDER_MAX_ATTEMPTS must be positive.")
        if self.performance_hard_page_limit < 1:
            raise ValueError("PERFORMANCE_HARD_PAGE_LIMIT must be positive.")
        if self.performance_hard_page_limit > OBSERVABILITY_ABSOLUTE_PAGE_LIMIT:
            raise ValueError(
                "PERFORMANCE_HARD_PAGE_LIMIT cannot exceed the absolute application ceiling "
                f"of {OBSERVABILITY_ABSOLUTE_PAGE_LIMIT}."
            )
        if not 1 <= self.performance_default_page_limit <= self.performance_hard_page_limit:
            raise ValueError(
                "PERFORMANCE_DEFAULT_PAGE_LIMIT must be between 1 and the hard Page limit."
            )
        if self.performance_max_provider_requests < 1:
            raise ValueError("PERFORMANCE_MAX_PROVIDER_REQUESTS must be positive.")
        if not 1 <= self.performance_crux_queries_per_minute <= CRUX_OFFICIAL_QUERIES_PER_MINUTE:
            raise ValueError(
                "PERFORMANCE_CRUX_QUERIES_PER_MINUTE must be between 1 and the current "
                f"provider ceiling of {CRUX_OFFICIAL_QUERIES_PER_MINUTE}."
            )
        if self.accessibility_hard_page_limit < 1:
            raise ValueError("ACCESSIBILITY_HARD_PAGE_LIMIT must be positive.")
        if self.accessibility_hard_page_limit > OBSERVABILITY_ABSOLUTE_PAGE_LIMIT:
            raise ValueError(
                "ACCESSIBILITY_HARD_PAGE_LIMIT cannot exceed the absolute application ceiling "
                f"of {OBSERVABILITY_ABSOLUTE_PAGE_LIMIT}."
            )
        if not 1 <= self.accessibility_default_page_limit <= self.accessibility_hard_page_limit:
            raise ValueError(
                "ACCESSIBILITY_DEFAULT_PAGE_LIMIT must be between 1 and the hard Page limit."
            )
        if self.accessibility_max_audit_count < 1:
            raise ValueError("ACCESSIBILITY_MAX_AUDIT_COUNT must be positive.")
        if self.accessibility_max_payload_bytes < 1:
            raise ValueError("ACCESSIBILITY_MAX_PAYLOAD_BYTES must be positive.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
