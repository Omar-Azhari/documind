from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, now_column, pk


class EvalDataset(Base):
    __tablename__ = "eval_datasets"

    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(120))
    version: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64))
    item_count: Mapped[int] = mapped_column(Integer)
    query_count: Mapped[int] = mapped_column(Integer, server_default=sa_text("0"))
    manifest: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (UniqueConstraint("name", "version", name="name_version"),)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_datasets.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    config: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    metrics: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    triggered_by: Mapped[str] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = now_column()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (Index("ix_eval_runs_started", "started_at"),)


class EvalItemResult(Base):
    __tablename__ = "eval_item_results"

    id: Mapped[uuid.UUID] = pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    item_key: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(24))
    field_key: Mapped[str | None] = mapped_column(String(64))
    expected: Mapped[Any] = mapped_column(JSONB, nullable=True)
    actual: Mapped[Any] = mapped_column(JSONB, nullable=True)
    outcome: Mapped[str] = mapped_column(String(32))
    failure_category: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
