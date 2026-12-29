from celery import Celery

from app.config import get_settings

settings = get_settings()

celery_app = Celery("ingest", broker=settings.redis_url, include=["app.tasks.jobs"])
celery_app.conf.update(
    task_always_eager=settings.celery_always_eager,
    task_eager_propagates=False,
    task_ignore_result=True,
    task_track_started=False,
    worker_prefetch_multiplier=1,  # long-running jobs: never hoard messages
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600},
    worker_hijack_root_logger=False,
    timezone="UTC",
)
