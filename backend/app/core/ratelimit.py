"""Fixed-window rate limiting. Redis when available (shared across API replicas), else in-process."""

from __future__ import annotations

import threading
import time
from functools import lru_cache

from app.core.config import get_settings
from app.core.errors import RateLimited


class _MemoryWindow:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, tuple[int, float]] = {}

    def hit(self, key: str, window: int) -> int:
        now = time.monotonic()
        with self._lock:
            count, reset = self._counts.get(key, (0, now + window))
            if now >= reset:
                count, reset = 0, now + window
            count += 1
            self._counts[key] = (count, reset)
            if len(self._counts) > 50_000:  # bound memory
                self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            return count


class RateLimiter:
    def __init__(self) -> None:
        self._memory = _MemoryWindow()
        self._redis = None
        url = get_settings().redis_url
        if url:
            import redis

            self._redis = redis.Redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5)

    def check(self, bucket: str, identity: str, limit: int, window_seconds: int = 60) -> None:
        if get_settings().app_env == "test" and bucket != "test":
            return
        slot = int(time.time() // window_seconds)
        key = f"documind:rl:{bucket}:{identity}:{slot}"
        count: int
        try:
            if self._redis is None:
                raise RuntimeError("no redis")
            pipe = self._redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_seconds + 1)
            count = int(pipe.execute()[0])
        except Exception:
            count = self._memory.hit(key, window_seconds)
        if count > limit:
            raise RateLimited(
                "Too many requests. Please wait a moment and try again.",
                details={
                    "bucket": bucket,
                    "limit": limit,
                    "window_seconds": window_seconds,
                    "retry_after": window_seconds - int(time.time()) % window_seconds,
                },
            )


@lru_cache
def get_rate_limiter() -> RateLimiter:
    return RateLimiter()
