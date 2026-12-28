from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, now_column, pk, updated_column

JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class IngestionJob(Base):
    """Durable job ledger. Claimed with FOR UPDATE SKIP LOCKED; leases expire via heartbeat."""

    __tablename__ = "ingestion_jobs"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), server_default=sa_text("'queued'"))
    stages: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    completed_stages: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    current_stage: Mapped[str | None] = mapped_column(String(32))
    attempts: Mapped[int] = mapped_column(Integer, server_default=sa_text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, server_default=sa_text("3"))
    priority: Mapped[int] = mapped_column(Integer, server_default=sa_text("2"))
    next_run_at: Mapped[datetime] = now_column()
    locked_by: Mapped[str | None] = mapped_column(String(120))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("template_versions.id", ondelete="SET NULL")
    )
    options: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = now_column()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_column()

    __table_args__ = (
        CheckConstraint(f"status in {JOB_STATUSES}", name="status_valid"),
        CheckConstraint("attempts >= 0 and attempts <= max_attempts + 1", name="attempts_bounded"),
        Index("ix_jobs_claim", "status", "priority", "next_run_at"),
        Index("ix_jobs_ws_document", "workspace_id", "document_id"),
    )


class StageAttempt(Base):
    __tablename__ = "job_stage_attempts"

    id: Mapped[uuid.UUID] = pk()
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(32))
    attempt_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    worker_id: Mapped[str | None] = mapped_column(String(120))
    started_at: Mapped[datetime] = now_column()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))

    __table_args__ = (
        CheckConstraint("status in ('running','succeeded','failed','skipped','released')", name="status_valid"),
    )


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(200))
    pid: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    current_job_id: Mapped[uuid.UUID | None] = mapped_column()
    started_at: Mapped[datetime] = now_column()
    last_seen_at: Mapped[datetime] = now_column()
    capabilities: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
