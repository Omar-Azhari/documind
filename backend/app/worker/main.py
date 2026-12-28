"""Worker process: `python -m app.worker.main`.

Loop: reap stale leases -> claim -> run -> repeat; when idle, wait on the Redis doorbell (or poll).
SIGINT/SIGTERM (or CTRL_BREAK on Windows) finishes the current stage, releases the job and exits.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert

from app.adapters.queue import get_notifier
from app.core.config import get_settings
from app.core.logging import configure_logging, log_event
from app.db.models import WorkerHeartbeat
from app.db.session import new_session
from app.domain.pipeline import jobs
from app.worker.runner import run_job

log = logging.getLogger("documind.worker")


class Worker:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stopping = threading.Event()
        self.current_job: uuid.UUID | None = None

    def _beat(self, status: str) -> None:
        now = datetime.now(UTC)
        with new_session() as db:
            stmt = insert(WorkerHeartbeat).values(
                worker_id=self.worker_id,
                hostname=socket.gethostname(),
                pid=os.getpid(),
                status=status,
                current_job_id=self.current_job,
                started_at=now,
                last_seen_at=now,
                capabilities={
                    "ocr": self.settings.ocr_provider,
                    "extraction": "deterministic",
                    "embeddings": self.settings.embeddings_provider,
                },
            )
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["worker_id"],
                    set_={"status": status, "current_job_id": self.current_job, "last_seen_at": now},
                )
            )
            db.commit()

    def _signal(self, signum: int, _frame: object) -> None:
        log_event(log, "shutdown requested", signal=signum, current_job=str(self.current_job))
        self.stopping.set()

    def run(self) -> None:
        for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)):
            if sig is not None:
                signal.signal(sig, self._signal)
        notifier = get_notifier()
        log_event(log, "worker started", worker_id=self.worker_id, notifier=type(notifier).__name__)
        last_reap = 0.0
        last_beat = 0.0
        while not self.stopping.is_set():
            now = time.monotonic()
            try:
                if now - last_beat > self.settings.worker_heartbeat_seconds:
                    self._beat("idle" if self.current_job is None else "busy")
                    last_beat = now
                if now - last_reap > 15:
                    with new_session() as db:
                        reaped = jobs.reap_stale(db)
                    if reaped:
                        log_event(log, "reaped stale jobs", count=reaped)
                    last_reap = now
                with new_session() as db:
                    job_id = jobs.claim(db, self.worker_id)
            except Exception:
                log.exception("worker loop error; backing off")
                self.stopping.wait(3)
                continue
            if job_id is None:
                notifier.wait(self.settings.worker_poll_seconds)
                continue
            self.current_job = job_id
            self._beat("busy")
            try:
                run_job(job_id, self.worker_id, should_stop=self.stopping.is_set)
            finally:
                self.current_job = None
        self._beat("stopped")
        log_event(log, "worker stopped", worker_id=self.worker_id)


def main() -> None:
    configure_logging()
    Worker().run()


if __name__ == "__main__":
    main()
