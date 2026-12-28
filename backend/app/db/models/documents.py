from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, now_column, pk, updated_column

DOC_TYPES = ("invoice", "purchase_order", "policy", "unknown")
DOC_STATUSES = ("queued", "processing", "needs_review", "ready", "approved", "rejected", "indexed", "failed")


class Document(Base):
    """A logical document. Bytes live in immutable `DocumentVersion`s."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300))
    doc_type: Mapped[str] = mapped_column(String(32), server_default=sa_text("'unknown'"))
    doc_type_source: Mapped[str] = mapped_column(String(16), server_default=sa_text("'classifier'"))
    classification: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(24), server_default=sa_text("'queued'"))
    flags: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    flag_count: Mapped[int] = mapped_column(Integer, server_default=sa_text("0"))
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="SET NULL", use_alter=True)
    )
    active_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("extraction_runs.id", ondelete="SET NULL", use_alter=True)
    )
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    priority: Mapped[int] = mapped_column(Integer, server_default=sa_text("2"))
    document_date: Mapped[date | None] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer, server_default=sa_text("1"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column()
    created_at: Mapped[datetime] = now_column()
    updated_at: Mapped[datetime] = updated_column()

    __table_args__ = (
        CheckConstraint(f"doc_type in {DOC_TYPES}", name="doc_type_valid"),
        CheckConstraint(f"status in {DOC_STATUSES}", name="status_valid"),
        CheckConstraint("priority between 1 and 3", name="priority_range"),
        Index("ix_documents_ws_status_updated", "workspace_id", "status", "updated_at"),
        Index("ix_documents_ws_created", "workspace_id", "created_at"),
        Index("ix_documents_ws_type", "workspace_id", "doc_type"),
        Index("ix_documents_ws_assignee", "workspace_id", "assignee_id"),
    )


class DocumentVersion(Base):
    """Immutable bytes + metadata. A re-upload of changed content creates a new version."""

    __tablename__ = "document_versions"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    version_no: Mapped[int] = mapped_column(Integer)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(300))
    page_count: Mapped[int | None] = mapped_column(Integer)
    pdf_info: Mapped[dict[str, Any]] = mapped_column(server_default=sa_text("'{}'::jsonb"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        UniqueConstraint("document_id", "version_no", name="document_version_no"),
        Index("ix_versions_ws_checksum", "workspace_id", "checksum_sha256"),
        CheckConstraint("char_length(checksum_sha256) = 64", name="checksum_len"),
    )


class Page(Base):
    __tablename__ = "pages"

    id: Mapped[uuid.UUID] = pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_versions.id", ondelete="CASCADE"))
    page_no: Mapped[int] = mapped_column(Integer)
    width: Mapped[float | None] = mapped_column(Float)
    height: Mapped[float | None] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text, server_default=sa_text("''"))
    # [{"t": str, "s": start_offset, "e": end_offset, "b": [x0, top, x1, bottom]}] in PDF points, top-left origin
    words: Mapped[list[Any]] = mapped_column(server_default=sa_text("'[]'::jsonb"))
    text_source: Mapped[str] = mapped_column(String(16))
    image_key: Mapped[str | None] = mapped_column(String(300))
    thumb_key: Mapped[str | None] = mapped_column(String(300))
    image_width: Mapped[int | None] = mapped_column(Integer)
    image_height: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = now_column()

    __table_args__ = (
        UniqueConstraint("version_id", "page_no", name="version_page"),
        CheckConstraint("text_source in ('pdf_text','ocr','plain','none')", name="text_source_valid"),
    )
