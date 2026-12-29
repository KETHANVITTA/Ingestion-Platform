import os
import tempfile

# Must run before any `app` import: settings are cached on first use.
os.environ.setdefault(
    "DATABASE_URL", os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://ingest:ingest@localhost:5432/ingest_test")
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ["CELERY_ALWAYS_EAGER"] = "true"
os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp(prefix="uploads-"))
os.environ.setdefault("BACKOFF_BASE_SECONDS", "0.01")
os.environ.setdefault("CANONICAL_SCHEMA_PATH", os.path.join(os.path.dirname(__file__), "..", "canonical_schema.json"))
