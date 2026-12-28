"""Deletion and retention. Deleting a document removes its versions, pages, fields, chunks (search index) and
jobs via cascades, and its stored objects (original, page images, thumbnails) from object storage."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.adapters.storage import get_storage
from app.core.config import get_settings
from app.db.models import Answer, Document, DocumentVersion, Question, User, Workspace
from app.domain import audit

log = logging.getLogger("documind.lifecycle")


def delete_document(db: Session, doc: Document, actor: User | None, reason: str) -> list[str]:
    """Delete in the DB (caller commits) and return storage prefixes to remove *after* the commit."""
    versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc.id)).all()
    prefixes = sorted({v.storage_key.rsplit("/", 1)[0] + "/" for v in versions})
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=actor.id if actor else None,
        action="document.deleted",
        entity_type="document",
        entity_id=doc.id,
        data={
            "title": doc.title,
            "versions": len(versions),
            "reason": reason,
            "sha256": [v.checksum_sha256 for v in versions],
        },
    )
    doc.current_version_id = None
    doc.active_run_id = None
    db.flush()
    db.delete(doc)
    return prefixes


def remove_objects(db: Session, workspace_id: uuid.UUID, prefixes: list[str]) -> int:
    storage = get_storage()
    removed = 0
    for p in prefixes:
        try:
            removed += storage.delete_prefix(p)
        except Exception as exc:
            log.warning("storage cleanup failed", extra={"fields": {"prefix": p}})
            audit.record(
                db,
                workspace_id=workspace_id,
                actor_id=None,
                action="storage.cleanup_failed",
                entity_type="storage",
                entity_id=p,
                data={"error": type(exc).__name__},
            )
            db.commit()
    return removed


def retention_days(ws: Workspace) -> int:
    return int((ws.settings or {}).get("retention_days", get_settings().retention_default_days))


def purge_candidates(db: Session, ws: Workspace) -> list[Document]:
    cutoff = datetime.now(UTC) - timedelta(days=retention_days(ws))
    return list(db.scalars(select(Document).where(Document.workspace_id == ws.id, Document.created_at < cutoff)))


def purge(db: Session, ws: Workspace, actor: User | None, dry_run: bool) -> dict[str, Any]:
    docs = purge_candidates(db, ws)
    cutoff = datetime.now(UTC) - timedelta(days=retention_days(ws))
    result: dict[str, Any] = {
        "retention_days": retention_days(ws),
        "cutoff": cutoff.isoformat(),
        "documents": len(docs),
        "dry_run": dry_run,
        "titles": [d.title for d in docs[:20]],
    }
    if dry_run:
        return result
    prefixes: list[str] = []
    for d in docs:
        prefixes += delete_document(db, d, actor, reason="retention")
    old_questions = select(Question.id).where(Question.workspace_id == ws.id, Question.created_at < cutoff)
    db.execute(delete(Answer).where(Answer.question_id.in_(old_questions)))
    db.execute(delete(Question).where(Question.workspace_id == ws.id, Question.created_at < cutoff))
    audit.record(
        db,
        workspace_id=ws.id,
        actor_id=actor.id if actor else None,
        action="retention.purged",
        entity_type="workspace",
        entity_id=ws.id,
        data={k: v for k, v in result.items() if k != "titles"},
    )
    db.commit()
    result["objects_removed"] = remove_objects(db, ws.id, prefixes)
    return result
