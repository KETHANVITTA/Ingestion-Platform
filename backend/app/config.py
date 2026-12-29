"""Central configuration. Every value can be overridden with an environment variable."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "api"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://ingest:ingest@localhost:5432/ingest"
    redis_url: str = "redis://localhost:6379/0"
    opensearch_url: str = "http://localhost:9200"
    opensearch_index: str = "records"

    canonical_schema_path: str = "canonical_schema.json"
    upload_dir: str = "/data/uploads"
    max_upload_bytes: int = 5 * 1024**3  # 5 GiB

    # --- processing ---
    default_chunk_size: int = 500
    fuzzy_max_candidates: int = 500  # cap on candidates compared per block

    # --- retries (jobs and individual failures share the same backoff policy) ---
    job_max_retries: int = 3
    failure_max_attempts: int = 4
    backoff_base_seconds: float = 5.0
    backoff_factor: float = 2.0
    backoff_max_seconds: float = 600.0
    backoff_jitter: float = 0.2  # +/- 20 %

    # --- scheduler / reaper ---
    scheduler_tick_seconds: float = 10.0
    job_stale_after_seconds: int = 120  # running job without heartbeat => worker presumed dead
    job_requeue_after_seconds: int = 600  # queued job never picked up => re-enqueue (idempotent)
    index_pending_after_seconds: int = 30

    # --- celery ---
    celery_always_eager: bool = False  # used by tests

    health_port: int = 8081  # worker / scheduler health endpoint


@lru_cache
def get_settings() -> Settings:
    return Settings()
