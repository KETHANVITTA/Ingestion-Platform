"""Exponential backoff shared by job retries and per-record failure retries."""

import random
from datetime import UTC, datetime, timedelta

from app.config import Settings, get_settings


def backoff_seconds(attempt: int, settings: Settings | None = None, rng: random.Random | None = None) -> float:
    """Delay before retry number `attempt` (1-based): base * factor^(attempt-1), capped, +/- jitter."""
    s = settings or get_settings()
    delay = min(s.backoff_base_seconds * (s.backoff_factor ** max(attempt - 1, 0)), s.backoff_max_seconds)
    r = rng or random
    jitter = 1 + r.uniform(-s.backoff_jitter, s.backoff_jitter)
    return max(0.0, delay * jitter)


def next_retry_at(attempt: int, settings: Settings | None = None) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=backoff_seconds(attempt, settings))
