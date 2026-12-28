from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, now_column, pk

REVIEW_STATUSES = ("pending", "accepted", "rejected", "corrected")


class Template(Base):
    __tablename__ = "templates"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    doc_type: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("template_versions.id", ondelete="SET NULL", use_alter=True)
    )
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (UniqueConstraint("workspace_id", "doc_type", name="workspace_doc_type"),)


class TemplateVersion(Base):
    """Immutable schema snapshot. Extractions record which version produced them."""

    __tablename__ = "template_versions"

    id: Mapped[uuid.UUID] = pk()
    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("templates.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer)
    schema: Mapped[dict[str, Any]] = mapped_column()
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (UniqueConstraint("template_id", "version_no", name="template_version_no"),)


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_jobs.id", ondelete="SET NULL"))
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("template_versions.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(64))
    provider_version: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    document_issues: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    signals: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_column()


class ExtractedField(Base):
    """One extracted field. `raw_value` is what the extractor produced and is never modified;
    reviewer changes go to `current_value` and are logged in `review_edits`."""

    __tablename__ = "extracted_fields"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extraction_runs.id", ondelete="CASCADE"))
    field_key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(120))
    value_type: Mapped[str] = mapped_column(String(16))
    required: Mapped[bool] = mapped_column(Boolean, server_default=sa_text("false"))
    position: Mapped[int] = mapped_column(Integer, server_default=sa_text("0"))
    raw_text: Mapped[str | None] = mapped_column(Text)
    raw_value: Mapped[Any] = mapped_column(JSONB, nullable=True)
    current_value: Mapped[Any] = mapped_column(JSONB, nullable=True)
    review_status: Mapped[str] = mapped_column(String(16), server_default=sa_text("'pending'"))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    confidence_basis: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    alternatives: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    issues: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    revision: Mapped[int] = mapped_column(Integer, server_default=sa_text("1"))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        UniqueConstraint("run_id", "field_key", name="run_field"),
        CheckConstraint(f"review_status in {REVIEW_STATUSES}", name="review_status_valid"),
        CheckConstraint("confidence is null or (confidence >= 0 and confidence <= 1)", name="confidence_range"),
        Index("ix_fields_ws_document", "workspace_id", "document_id"),
    )
