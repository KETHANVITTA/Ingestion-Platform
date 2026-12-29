"""Create tables (idempotent). Runs as a one-shot `migrate` service before the app starts."""

import sys
import time

from sqlalchemy import text

from app.db import get_engine
from app.logging_config import configure_logging, get_logger
from app.models import Base

log = get_logger("init_db")


def init_db(retries: int = 30) -> None:
    engine = get_engine()
    for attempt in range(retries):
        try:
            with engine.begin() as conn:
                conn.execute(text("SELECT pg_advisory_xact_lock(727274)"))  # serialise concurrent starters
                Base.metadata.create_all(conn)
            log.info("database ready")
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("database not ready", attempt=attempt + 1, error=str(exc))
            time.sleep(2)
    sys.exit("database never became available")


def init_search(retries: int = 30) -> None:
    from app.search.backend import get_backend

    for attempt in range(retries):
        try:
            get_backend().ensure_index()
            log.info("search index ready")
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("search not ready", attempt=attempt + 1, error=str(exc))
            time.sleep(3)
    sys.exit("search backend never became available")


if __name__ == "__main__":
    configure_logging()
    init_db()
    init_search()
