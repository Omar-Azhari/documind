"""Executes one claimed job stage by stage, with a heartbeat thread holding the lease."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable

from app.core.config import get_settings
from app.core.logging import correlation_id, log_event
from app.db.models import IngestionJob
from app.db.session import new_session
from app.domain.pipeline import jobs
from app.domain.pipeline.stages import StageError, run_stage

log = logging.getLogger("documind.worker")


class _Heartbeat(threading.Thread):
    def __init__(self, job_id: uuid.UUID, worker_id: str) -> None:
        super().__init__(daemon=True, name=f"heartbeat-{job_id}")
        self.job_id = job_id
        self.worker_id = worker_id
        self.stage: str | None = None
        self.stop_event = threading.Event()
        self.lost = threading.Event()

    def run(self) -> None:
        interval = get_settings().worker_heartbeat_seconds
        while not self.stop_event.wait(interval):
            try:
                with new_session() as db:
                    if not jobs.heartbeat(db, self.job_id, self.worker_id, self.stage):
                        self.lost.set()
                        return
            except Exception:
                log.warning("heartbeat failed", exc_info=True)


def run_job(job_id: uuid.UUID, worker_id: str, should_stop: Callable[[], bool] = lambda: False) -> str:
    """Run a claimed job. Returns the final job status ('succeeded', 'queued' for a retry, 'failed', or
    'released' on shutdown)."""
    token = correlation_id.set(f"job-{str(job_id)[:8]}")
    beat = _Heartbeat(job_id, worker_id)
    beat.start()
    db = new_session()
    attempt = None
    try:
        job = db.get(IngestionJob, job_id)
        if job is None or job.status != "running" or job.locked_by != worker_id:
            return "skipped"
        log_event(
            log,
            "job started",
            job_id=str(job.id),
            kind=job.kind,
            attempt=job.attempts,
            resume_after=job.completed_stages,
        )
        for stage in job.stages:
            if stage in job.completed_stages:
                continue
            if should_stop():
                jobs.release(db, job, attempt)
                log_event(log, "job released for shutdown", job_id=str(job.id), stage=stage)
                return "released"
            if beat.lost.is_set():
                db.rollback()
                log_event(log, "lease lost; abandoning job", logging.WARNING, job_id=str(job.id), stage=stage)
                return "lost"
            beat.stage = stage
            attempt = jobs.start_stage(db, job, stage, worker_id)
            try:
                result = run_stage(db, job, stage)
            except StageError as exc:
                db.rollback()
                job = db.get(IngestionJob, job_id)  # reload after rollback
                assert job is not None
                attempt = db.merge(attempt)
                status = jobs.fail(db, job, attempt, exc.code, exc.message, exc.retryable)
                log_event(
                    log,
                    "stage failed",
                    logging.WARNING,
                    job_id=str(job.id),
                    stage=stage,
                    code=exc.code,
                    retryable=exc.retryable,
                    job_status=status,
                )
                return status
            except Exception as exc:
                db.rollback()
                job = db.get(IngestionJob, job_id)
                assert job is not None
                attempt = db.merge(attempt)
                status = jobs.fail(db, job, attempt, "stage_crashed", f"{type(exc).__name__}: {exc}", True)
                log.exception("stage crashed", extra={"fields": {"job_id": str(job_id), "stage": stage}})
                return status
            if beat.lost.is_set():
                db.rollback()  # never commit work after the lease moved to another worker
                return "lost"
            jobs.finish_stage(db, job, attempt, result.status, result.details)
            db.commit()
            log_event(log, "stage done", job_id=str(job.id), stage=stage, stage_status=result.status, **result.details)
        jobs.succeed(db, job)
        log_event(log, "job succeeded", job_id=str(job.id))
        return "succeeded"
    finally:
        beat.stop_event.set()
        db.close()
        correlation_id.reset(token)


def drain(worker_id: str, max_jobs: int = 1000, workspace_id: uuid.UUID | None = None) -> int:
    """Run queued jobs inline until the queue is empty (used by seeding, evaluation and tests)."""
    count = 0
    while count < max_jobs:
        with new_session() as db:
            job_id = jobs.claim(db, worker_id, workspace_id)
        if job_id is None:
            break
        run_job(job_id, worker_id)
        count += 1
    return count
