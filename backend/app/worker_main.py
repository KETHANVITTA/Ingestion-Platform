"""Worker entrypoint: `python -m app.worker_main` (Celery worker + health endpoint)."""

from celery.signals import worker_ready

from app.config import get_settings
from app.health_server import start_health_server
from app.logging_config import configure_logging
from app.tasks.celery_app import celery_app


@worker_ready.connect
def _on_ready(**_):
    start_health_server("worker")


def main() -> None:
    get_settings()
    configure_logging()
    celery_app.worker_main(["worker", "--loglevel=INFO", "--concurrency=2", "--without-gossip", "--without-mingle"])


if __name__ == "__main__":
    main()
