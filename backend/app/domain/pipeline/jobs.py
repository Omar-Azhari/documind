"""Durable job ledger on PostgreSQL.

* Claiming uses `FOR UPDATE SKIP LOCKED`, so any number of workers can poll the same table safely.
* A claimed job holds a lease: the worker refreshes `heartbeat_at`; a job whose heartbeat is older than the
  lease is "stale" and the reaper puts it back in the queue (or fails it once attempts are exhausted).
* Stages are recorded as they complete, so a retried job resumes after the last completed stage.
* Redis is only a doorbell (see app/adapters/queue.py). If it is down, workers fall back to polling.
"""

from __future__ import annotations

import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.queue import get_notifier
from app.core.config import get_settings
from app.db.models import Document, DocumentVersion, IngestionJob, StageAttempt, User

log = logging.getLogger("documind.jobs")

INGEST_STAGES = ["parse", "classify", "extract", "validate", "index", "finalize"]
REPROCESS_STAGES = ["extract", "validate", "finalize"]


def utcnow() -> datetime:
    return datetime.now(UTC)


def _insert_job(db: Session, values: dict[str, Any]) -> IngestionJob:
    stmt = insert(IngestionJob).values(**values).on_conflict_do_nothing(index_elements=["idempotency_key"])
    db.execute(stmt)
    job = db.scalar(select(IngestionJob).where(IngestionJob.idempotency_key == values["idempotency_key"]))
    assert job is not None
    return job


def enqueue_ingest(
    db: Session,
    *,
    document: Document,
    version: DocumentVersion,
    user: User | None,
    options: dict[str, Any] | None = None,
) -> IngestionJob:
    """One ingest job per document version. Re-enqueueing the same version returns the existing job."""
    settings = get_settings()
    job = _insert_job(
        db,
        {
            "workspace_id": document.workspace_id,
            "document_id": document.id,
            "version_id": version.id,
            "kind": "ingest",
            "stages": INGEST_STAGES,
            "max_attempts": settings.job_max_attempts,
            "priority": document.priority,
            "idempotency_key": f"ingest:{version.id}",
            "options": options or {},
            "created_by": user.id if user else None,
        },
    )
    db.flush()
    _after_commit_notify(db)
    return job


def enqueue_reprocess(
    db: Session, *, document: Document, template_version_id: uuid.UUID | None, user: User | None
) -> tuple[IngestionJob, bool]:
    """Re-run extraction with a template version. Returns (job, created). An in-flight identical request is
    returned instead of duplicated."""
    settings = get_settings()
    base = f"reprocess:{document.current_version_id}:{template_version_id}"
    active = db.scalar(
        select(IngestionJob).where(
            IngestionJob.idempotency_key.like(base + "%"), IngestionJob.status.in_(("queued", "running"))
        )
    )
    if active is not None:
        return active, False
    n = (
        db.scalar(
            select(text("count(*)")).select_from(IngestionJob).where(IngestionJob.idempotency_key.like(base + "%"))
        )
        or 0
    )
    job = _insert_job(
        db,
        {
            "workspace_id": document.workspace_id,
            "document_id": document.id,
            "version_id": document.current_version_id,
            "kind": "reprocess",
            "stages": REPROCESS_STAGES,
            "max_attempts": settings.job_max_attempts,
            "priority": 1,
            "idempotency_key": f"{base}:{n + 1}",
            "template_version_id": template_version_id,
            "options": {},
            "created_by": user.id if user else None,
        },
    )
    db.flush()
    _after_commit_notify(db)
    return job, True


def _after_commit_notify(db: Session) -> None:
    from sqlalchemy import event

    def ring(_session: Session) -> None:
        # The doorbell is an optimisation: workers also poll, so a Redis outage only adds latency.
        try:
            get_notifier().notify()
        except Exception as exc:
            log.debug("queue doorbell unavailable: %s", type(exc).__name__)

    event.listen(db, "after_commit", ring, once=True)


def claim(db: Session, worker_id: str, workspace_id: uuid.UUID | None = None) -> uuid.UUID | None:
    scope = "and workspace_id = :ws" if workspace_id else ""
    row = db.execute(
        text(f"""
        update ingestion_jobs set status = 'running', locked_by = :w, locked_at = now(), heartbeat_at = now(),
               attempts = attempts + 1, started_at = coalesce(started_at, now()), updated_at = now()
         where id = (select id from ingestion_jobs
                      where status = 'queued' and next_run_at <= now() {scope}
                      order by priority, next_run_at
                      for update skip locked
                      limit 1)
        returning id, document_id
    """),
        {"w": worker_id, "ws": workspace_id},
    ).first()
    if row is None:
        db.commit()
        return None
    if row.document_id:
        db.execute(
            update(Document)
            .where(Document.id == row.document_id, Document.status.in_(("queued", "failed")))
            .values(status="processing")
        )
    db.commit()
    return row.id


def heartbeat(db: Session, job_id: uuid.UUID, worker_id: str, stage: str | None = None) -> bool:
    """Refresh the lease. False means the lease was lost (reaped or released) and work must stop."""
    res = db.execute(
        update(IngestionJob)
        .where(IngestionJob.id == job_id, IngestionJob.locked_by == worker_id, IngestionJob.status == "running")
        .values(heartbeat_at=utcnow(), **({"current_stage": stage} if stage else {}))
    )
    db.commit()
    return bool(res.rowcount)  # type: ignore[attr-defined]


def backoff_seconds(attempt: int) -> float:
    base = get_settings().job_backoff_base_seconds
    return float(base * (2 ** max(attempt - 1, 0)) + random.uniform(0, base / 2))


def start_stage(db: Session, job: IngestionJob, stage: str, worker_id: str) -> StageAttempt:
    attempt = StageAttempt(
        job_id=job.id,
        workspace_id=job.workspace_id,
        stage=stage,
        attempt_no=job.attempts,
        status="running",
        worker_id=worker_id,
    )
    job.current_stage = stage
    db.add(attempt)
    db.commit()
    return attempt


def finish_stage(
    db: Session,
    job: IngestionJob,
    attempt: StageAttempt,
    status: str = "succeeded",
    details: dict[str, Any] | None = None,
) -> None:
    now = utcnow()
    attempt.status = status
    attempt.finished_at = now
    attempt.duration_ms = int((now - attempt.started_at).total_seconds() * 1000)
    if details:
        attempt.details = details
    if attempt.stage not in job.completed_stages:
        job.completed_stages = [*job.completed_stages, attempt.stage]


def fail(db: Session, job: IngestionJob, attempt: StageAttempt | None, code: str, message: str, retryable: bool) -> str:
    """Record a failure. Returns the job's new status (queued for a retry, or failed)."""
    now = utcnow()
    if attempt is not None:
        attempt.status = "failed"
        attempt.finished_at = now
        attempt.duration_ms = int((now - attempt.started_at).total_seconds() * 1000)
        attempt.error_code = code
        attempt.error = message[:2000]
    job.last_error_code = code
    job.last_error = message[:2000]
    job.locked_by = None
    job.locked_at = None
    if retryable and job.attempts < job.max_attempts:
        job.status = "queued"
        job.next_run_at = now + timedelta(seconds=backoff_seconds(job.attempts))
    else:
        job.status = "failed"
        job.finished_at = now
        if job.document_id:
            doc = db.get(Document, job.document_id)
            if doc is not None and doc.status in ("queued", "processing"):
                doc.status = "failed"
                doc.flags = [{"code": code, "severity": "error", "message": message[:300], "source": "pipeline"}]
                doc.flag_count = 1
                doc.revision += 1
    db.commit()
    return job.status


def succeed(db: Session, job: IngestionJob) -> None:
    job.status = "succeeded"
    job.finished_at = utcnow()
    job.current_stage = None
    job.locked_by = None
    job.locked_at = None
    job.last_error = None
    job.last_error_code = None
    db.commit()


def release(db: Session, job: IngestionJob, attempt: StageAttempt | None) -> None:
    """Graceful shutdown: give the job back without spending an attempt."""
    if attempt is not None and attempt.status == "running":
        attempt.status = "released"
        attempt.finished_at = utcnow()
    job.status = "queued"
    job.attempts = max(job.attempts - 1, 0)
    job.locked_by = None
    job.locked_at = None
    job.next_run_at = utcnow()
    db.commit()


def reap_stale(db: Session) -> int:
    """Requeue (or fail) running jobs whose worker stopped heartbeating."""
    settings = get_settings()
    cutoff = utcnow() - timedelta(seconds=settings.job_lease_seconds)
    stale = db.scalars(
        select(IngestionJob)
        .where(IngestionJob.status == "running", IngestionJob.heartbeat_at < cutoff)
        .with_for_update(skip_locked=True)
    ).all()
    for job in stale:
        running = db.scalars(
            select(StageAttempt).where(StageAttempt.job_id == job.id, StageAttempt.status == "running")
        ).all()
        for a in running:
            a.status = "failed"
            a.finished_at = utcnow()
            a.error_code = "worker_lost"
            a.error = f"No heartbeat from {a.worker_id} for {settings.job_lease_seconds} s."
        fail(
            db,
            job,
            None,
            "worker_lost",
            f"Worker {job.locked_by} stopped responding during '{job.current_stage}'.",
            retryable=True,
        )
    db.commit()
    return len(stale)


def retry(db: Session, job: IngestionJob) -> IngestionJob:
    """Manual retry of a failed job: fresh attempt budget, completed stages are kept, injected faults cleared."""
    job.status = "queued"
    job.attempts = 0
    job.next_run_at = utcnow()
    job.finished_at = None
    job.options = {k: v for k, v in (job.options or {}).items() if k != "fault"}
    if job.document_id:
        doc = db.get(Document, job.document_id)
        if doc is not None:
            doc.status = "queued"
            doc.flags = []
            doc.flag_count = 0
            doc.revision += 1
    db.flush()
    _after_commit_notify(db)
    return job


def progress(job: IngestionJob) -> dict[str, Any]:
    done = len(job.completed_stages or [])
    total = len(job.stages or []) or 1
    return {"completed": done, "total": total, "percent": round(done * 100 / total), "current_stage": job.current_stage}
