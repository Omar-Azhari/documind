"""Job wake-up signal.

Postgres holds the durable job ledger (see app/domain/pipeline/jobs.py). Redis is only a doorbell: when an
API process enqueues a job it rings; idle workers block on the bell instead of polling. If Redis is not
configured or is down, workers fall back to polling the database every `worker_poll_seconds`, so no job is
ever lost or stuck because of Redis.
"""

from __future__ import annotations

import logging
import time
from functools import lru_cache
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger("documind.queue")
BELL_KEY = "documind:jobs:bell"


class JobNotifier(Protocol):
    name: str

    def notify(self) -> None: ...
    def wait(self, timeout: float) -> None: ...
    def health(self) -> bool: ...


class PollingNotifier:
    name = "database-polling"

    def notify(self) -> None:
        return None

    def wait(self, timeout: float) -> None:
        time.sleep(timeout)

    def health(self) -> bool:
        return True


class RedisNotifier:
    name = "redis"

    def __init__(self, url: str) -> None:
        import redis

        self._redis = redis.Redis.from_url(url, socket_connect_timeout=1.0, socket_timeout=10.0)

    def notify(self) -> None:
        try:
            pipe = self._redis.pipeline()
            pipe.lpush(BELL_KEY, "1")
            pipe.ltrim(BELL_KEY, 0, 99)  # the bell carries no data; bound its size
            pipe.execute()
        except Exception as exc:  # Redis is optional; the worker will still find the job by polling.
            log.warning("job bell unavailable: %s", type(exc).__name__)

    def wait(self, timeout: float) -> None:
        try:
            self._redis.blpop([BELL_KEY], timeout=max(1, int(timeout)))
        except Exception:
            time.sleep(timeout)

    def health(self) -> bool:
        try:
            return bool(self._redis.ping())
        except Exception:
            return False


@lru_cache
def get_notifier() -> JobNotifier:
    url = get_settings().redis_url
    if not url:
        return PollingNotifier()
    return RedisNotifier(url)
