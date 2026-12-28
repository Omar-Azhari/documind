"""Pipeline stages. Each stage is idempotent: re-running it after a crash replaces what a previous attempt
wrote for the same job, so a resumed job never duplicates pages, fields or chunks."""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.adapters.embeddings import get_embedder
from app.adapters.storage import get_storage
from app.core.config import get_settings
from app.db.models import (
    Chunk,
    Document,
    DocumentVersion,
    ExtractedField,
    ExtractionRun,
    IngestionJob,
    Page,
    Workspace,
)
from app.domain.classification import classify
from app.domain.extraction import deterministic
from app.domain.extraction.untrusted import text_is_instruction_like
from app.domain.parsing.isolation import parse_isolated
from app.domain.parsing.model import PageView, ParseError, build_page_view
from app.domain.template_store import resolve
from app.domain.validation import FieldState, blocking_issues, validate


class StageError(Exception):
    def __init__(self, code: str, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class StageResult:
    status: str = "succeeded"  # succeeded | skipped
    details: dict[str, Any] = field(default_factory=dict)


def workspace_prefs(ws: Workspace) -> dict[str, Any]:
    s = ws.settings or {}
    return {
        "date_order": s.get("date_order", "DMY"),
        "low_confidence_threshold": float(s.get("low_confidence_threshold", 0.6)),
    }


def _version_prefix(version: DocumentVersion) -> str:
    return version.storage_key.rsplit("/", 1)[0]


def load_page_views(db: Session, version_id: uuid.UUID) -> list[PageView]:
    pages = db.scalars(select(Page).where(Page.version_id == version_id).order_by(Page.page_no)).all()
    return [build_page_view(p.page_no, p.text, p.words, p.text_source, p.width, p.height) for p in pages]


def _maybe_fault(job: IngestionJob, stage: str) -> None:
    """Demo/test-only failure injection for exercising retries and recovery. Disabled in production."""
    fault = (job.options or {}).get("fault")
    if not fault or fault.get("stage") != stage or get_settings().app_env == "production":
        return
    mode = fault.get("mode", "until_retry")
    if mode == "once" and job.attempts <= 1:
        raise StageError("injected_transient", f"Injected transient failure in '{stage}' (demo fault).", True)
    if mode == "until_retry":
        raise StageError("injected_fault", f"Injected failure in '{stage}'. Use Retry to clear it (demo fault).", False)
    if mode == "crash":
        os._exit(17)  # simulates a worker dying mid-stage; the reaper recovers the job


# ---------------------------------------------------------------- parse
def stage_parse(db: Session, job: IngestionJob) -> StageResult:
    settings = get_settings()
    version = db.get(DocumentVersion, job.version_id)
    if version is None:
        raise StageError("version_missing", "The document version no longer exists.", False)
    storage = get_storage()
    data = storage.get(version.storage_key)
    kind = "pdf" if version.mime == "application/pdf" else "text"
    fd, tmp = tempfile.mkstemp(suffix=".pdf" if kind == "pdf" else ".txt", prefix="dm-parse-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        opts = {
            "max_pages": settings.pdf_max_pages,
            "render_scale": settings.render_scale,
            "max_chars": settings.text_max_chars,
            "memory_mb": settings.parse_memory_mb,
            "ocr_timeout": settings.parse_timeout_seconds,
        }
        try:
            parsed = parse_isolated(kind, tmp, opts, settings.parse_timeout_seconds)
        except ParseError as exc:
            raise StageError(exc.code, exc.message, exc.retryable) from exc
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
    prefix = _version_prefix(version)
    db.execute(delete(Page).where(Page.version_id == version.id))
    for p in parsed.pages:
        image_key = thumb_key = None
        if p.image_png:
            image_key = f"{prefix}/pages/{p.page_no}.png"
            storage.put(image_key, p.image_png, "image/png")
        if p.thumb_png:
            thumb_key = f"{prefix}/thumbs/{p.page_no}.png"
            storage.put(thumb_key, p.thumb_png, "image/png")
        db.add(
            Page(
                workspace_id=version.workspace_id,
                version_id=version.id,
                page_no=p.page_no,
                width=p.width,
                height=p.height,
                text=p.text,
                words=p.words,
                text_source=p.text_source,
                image_key=image_key,
                thumb_key=thumb_key,
                image_width=p.image_width,
                image_height=p.image_height,
            )
        )
    version.page_count = len(parsed.pages)
    version.pdf_info = {**parsed.info, "warnings": parsed.warnings}
    return StageResult(
        details={
            "pages": len(parsed.pages),
            "warnings": [w["code"] for w in parsed.warnings],
            "text_sources": sorted({p.text_source for p in parsed.pages}),
        }
    )


# ---------------------------------------------------------------- classify
def stage_classify(db: Session, job: IngestionJob) -> StageResult:
    doc = db.get(Document, job.document_id)
    assert doc is not None
    pages = load_page_views(db, job.version_id)  # type: ignore[arg-type]
    result: dict[str, Any] = (
        classify(pages)
        if any(p.text.strip() for p in pages)
        else {"doc_type": "unknown", "confidence": 0.0, "scores": {}, "evidence": [], "method": "no-text"}
    )
    doc.classification = result
    if doc.doc_type_source != "user":
        doc.doc_type = result["doc_type"]
        doc.doc_type_source = "classifier"
    return StageResult(details={"doc_type": doc.doc_type, "confidence": result["confidence"]})


# ---------------------------------------------------------------- extract
def stage_extract(db: Session, job: IngestionJob) -> StageResult:
    doc = db.get(Document, job.document_id)
    assert doc is not None
    ws = db.get(Workspace, doc.workspace_id)
    assert ws is not None
    tv, schema = resolve(db, doc.workspace_id, doc.doc_type, job.template_version_id)
    if schema is None:
        return StageResult("skipped", {"reason": f"No extraction template for type '{doc.doc_type}'."})
    pages = load_page_views(db, job.version_id)  # type: ignore[arg-type]
    started = time.monotonic()
    prefs = workspace_prefs(ws)
    out = deterministic.extract(pages, schema, prefs["date_order"])
    duration = int((time.monotonic() - started) * 1000)
    # Idempotency: an earlier attempt of this job may have written a run before crashing.
    db.execute(delete(ExtractionRun).where(ExtractionRun.job_id == job.id))
    run = ExtractionRun(
        workspace_id=doc.workspace_id,
        document_id=doc.id,
        version_id=job.version_id,
        job_id=job.id,
        template_version_id=tv.id if tv else None,
        provider=out.provider,
        provider_version=out.provider_version,
        config={
            "date_order": prefs["date_order"],
            "template_version": tv.version_no if tv else None,
            "confidence": "heuristic, uncalibrated",
        },
        document_issues=[{**i, "source": "extraction"} for i in out.document_issues],
        signals=out.signals,
        duration_ms=duration,
    )
    db.add(run)
    db.flush()
    for fr in out.fields:
        issues = [{**i, "source": i.get("source", "extraction")} for i in fr.issues]
        db.add(
            ExtractedField(
                workspace_id=doc.workspace_id,
                document_id=doc.id,
                run_id=run.id,
                field_key=fr.key,
                label=fr.label,
                value_type=fr.value_type,
                required=fr.required,
                position=fr.position,
                raw_text=fr.raw_text,
                raw_value=fr.value,
                current_value=fr.value,
                review_status="pending",
                confidence=round(fr.confidence, 3) if fr.confidence is not None else None,
                confidence_basis=fr.basis,
                evidence=fr.evidence,
                alternatives=fr.alternatives,
                issues=issues,
            )
        )
    doc.active_run_id = run.id
    found = sum(1 for f in out.fields if f.value not in (None, [], ""))
    return StageResult(
        details={
            "provider": out.provider,
            "fields_found": found,
            "fields": len(out.fields),
            "template_version": tv.version_no if tv else None,
            "duration_ms": duration,
        }
    )


# ---------------------------------------------------------------- validate
def revalidate(db: Session, doc: Document) -> dict[str, Any]:
    """Recompute validation issues for the active run from current values. Used by the pipeline and after
    every review edit. Returns a summary used for the document status."""
    if doc.active_run_id is None:
        return {"blocking": [], "warnings": 0}
    run = db.get(ExtractionRun, doc.active_run_id)
    assert run is not None
    ws = db.get(Workspace, doc.workspace_id)
    assert ws is not None
    _, schema = resolve(db, doc.workspace_id, doc.doc_type, run.template_version_id)
    if schema is None:
        return {"blocking": [], "warnings": 0}
    fields = db.scalars(select(ExtractedField).where(ExtractedField.run_id == run.id)).all()
    states = {
        f.field_key: FieldState(
            f.field_key,
            f.current_value,
            f.review_status,
            float(f.confidence) if f.confidence is not None else None,
            [i for i in (f.issues or []) if i.get("source") == "extraction"],
        )
        for f in fields
    }
    extraction_doc = [i for i in (run.document_issues or []) if i.get("source") == "extraction"]
    per_field, doc_issues = validate(schema, states, extraction_doc, workspace_prefs(ws)["low_confidence_threshold"])
    for f in fields:
        new = [{**i, "source": i.get("source", "validation")} for i in per_field.get(f.field_key, [])]
        if new != (f.issues or []):
            f.issues = new
    run.document_issues = [{**i, "source": i.get("source", "validation")} for i in doc_issues]
    blocking = blocking_issues(per_field, doc_issues)
    warnings = sum(1 for v in per_field.values() for i in v if i["severity"] == "warning" and not i.get("resolved"))
    warnings += sum(1 for i in doc_issues if i["severity"] == "warning" and not i.get("resolved"))
    return {"blocking": blocking, "warnings": warnings, "per_field": per_field, "doc_issues": doc_issues}


def stage_validate(db: Session, job: IngestionJob) -> StageResult:
    doc = db.get(Document, job.document_id)
    assert doc is not None
    if doc.active_run_id is None or doc.doc_type not in ("invoice", "purchase_order"):
        return StageResult("skipped", {"reason": "Nothing extracted to validate."})
    summary = revalidate(db, doc)
    return StageResult(details={"blocking": len(summary["blocking"]), "warnings": summary["warnings"]})


# ---------------------------------------------------------------- index
CHUNK_CHARS = 700


def chunk_page(text: str) -> list[tuple[int, int]]:
    """Split page text on line boundaries into ~700-character spans, with a one-line overlap."""
    spans: list[tuple[int, int]] = []
    lines: list[tuple[int, int]] = []
    pos = 0
    for raw in text.split("\n"):
        if raw.strip():
            lines.append((pos, pos + len(raw)))
        pos += len(raw) + 1
    i = 0
    while i < len(lines):
        start = lines[i][0]
        j = i
        while j + 1 < len(lines) and lines[j + 1][1] - start <= CHUNK_CHARS:
            j += 1
        spans.append((start, lines[j][1]))
        if j + 1 >= len(lines):
            break
        i = j if j > i else j + 1  # one-line overlap keeps a label and its value together
    return spans


def stage_index(db: Session, job: IngestionJob) -> StageResult:
    doc = db.get(Document, job.document_id)
    assert doc is not None
    pages = db.scalars(select(Page).where(Page.version_id == job.version_id).order_by(Page.page_no)).all()
    db.execute(delete(Chunk).where(Chunk.document_id == doc.id))  # only the current version is searchable
    embedder = get_embedder()
    rows: list[Chunk] = []
    for p in pages:
        for idx, (s, e) in enumerate(chunk_page(p.text)):
            body = p.text[s:e]
            rows.append(
                Chunk(
                    workspace_id=doc.workspace_id,
                    document_id=doc.id,
                    version_id=p.version_id,
                    page_no=p.page_no,
                    chunk_index=idx,
                    title=doc.title,
                    text=body,
                    start_offset=s,
                    end_offset=e,
                    flags=["instruction_like"] if text_is_instruction_like(body) else [],
                )
            )
    if embedder is not None and rows:
        vectors = embedder.embed([f"{r.title}\n{r.text}" for r in rows])
        for r, v in zip(rows, vectors, strict=True):
            r.embedding = v
            r.embedding_model = embedder.name
    db.add_all(rows)
    return StageResult(details={"chunks": len(rows), "embedding_model": embedder.name if embedder else None})


# ---------------------------------------------------------------- finalize
def document_flags(db: Session, doc: Document, summary: dict[str, Any]) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    version = db.get(DocumentVersion, doc.current_version_id) if doc.current_version_id else None
    for w in (version.pdf_info or {}).get("warnings", []) if version else []:
        flags.append(
            {"code": w["code"], "severity": w.get("severity", "warning"), "message": w["message"], "source": "parse"}
        )
    if doc.doc_type == "unknown":
        flags.append(
            {
                "code": "unknown_type",
                "severity": "warning",
                "source": "classify",
                "message": "The document type could not be determined. Set it and reprocess.",
            }
        )
    for key, issues in (summary.get("per_field") or {}).items():
        for i in issues:
            if not i.get("resolved") and i["severity"] in ("error", "warning"):
                flags.append(
                    {
                        "code": i["code"],
                        "severity": i["severity"],
                        "field": key,
                        "message": i["message"],
                        "source": i.get("source", "validation"),
                    }
                )
    for i in summary.get("doc_issues") or []:
        if not i.get("resolved"):
            flags.append(
                {
                    "code": i["code"],
                    "severity": i["severity"],
                    "message": i["message"],
                    "source": i.get("source", "validation"),
                }
            )
    return flags


def refresh_document_state(db: Session, doc: Document, summary: dict[str, Any] | None = None) -> None:
    """Derive status, flags, priority and document date from the current fields. Never touches approved or
    rejected documents' status (those are human decisions)."""
    summary = summary if summary is not None else revalidate(db, doc)
    flags = document_flags(db, doc, summary)
    doc.flags = flags
    doc.flag_count = len(flags)
    errors = sum(1 for f in flags if f["severity"] == "error")
    if doc.doc_type in ("invoice", "purchase_order") and doc.active_run_id:
        fields = {
            f.field_key: f
            for f in db.scalars(select(ExtractedField).where(ExtractedField.run_id == doc.active_run_id)).all()
        }
        date_field = fields.get("invoice_date") or fields.get("order_date")
        if date_field and isinstance(date_field.current_value, str):
            try:
                doc.document_date = date.fromisoformat(date_field.current_value)
            except ValueError:
                doc.document_date = None
        if doc.status not in ("approved", "rejected"):
            doc.status = "needs_review" if flags else "ready"
    elif doc.status not in ("approved", "rejected"):
        doc.status = "needs_review" if doc.doc_type == "unknown" or errors else "indexed"
    doc.priority = 1 if errors else (2 if flags else 3)


def stage_finalize(db: Session, job: IngestionJob) -> StageResult:
    doc = db.get(Document, job.document_id)
    assert doc is not None
    if job.kind == "reprocess" and doc.status in ("approved", "rejected"):
        doc.status = "needs_review"  # a new extraction must be reviewed again
        doc.approved_at = None
        doc.approved_by = None
    refresh_document_state(db, doc)
    doc.revision += 1
    return StageResult(details={"status": doc.status, "flags": doc.flag_count})


def stage_deliver(db: Session, job: IngestionJob) -> StageResult:
    from app.domain.webhooks import deliver

    return StageResult(details=deliver(db, job))


def stage_evaluate(db: Session, job: IngestionJob) -> StageResult:
    from app.domain.evaluation import execute

    run = execute(uuid.UUID(job.options["run_id"]), worker_id=f"eval:{job.locked_by}")
    return StageResult(details={"run_id": str(run.id), "duration_ms": run.duration_ms})


STAGES: dict[str, Callable[[Session, IngestionJob], StageResult]] = {
    "parse": stage_parse,
    "classify": stage_classify,
    "extract": stage_extract,
    "validate": stage_validate,
    "index": stage_index,
    "finalize": stage_finalize,
    "deliver": stage_deliver,
    "evaluate": stage_evaluate,
}


def run_stage(db: Session, job: IngestionJob, stage: str) -> StageResult:
    _maybe_fault(job, stage)
    return STAGES[stage](db, job)
