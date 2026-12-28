from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.adapters.storage import get_storage
from app.api.deps import WorkspaceContext, get_document, require
from app.api.schemas import (
    ApproveIn,
    Blocker,
    CommentIn,
    CommentOut,
    DecisionIn,
    DocumentDetail,
    DocumentList,
    DocumentPatchIn,
    DocumentSummary,
    FieldActionIn,
    FieldActionOut,
    HistoryEntry,
    JobOut,
    PageOut,
    ReprocessIn,
    RunOut,
    SignedUrlOut,
    UploadOut,
    UploadResultOut,
    UserRef,
)
from app.api.serializers import (
    field_out,
    fields_for_run,
    job_out,
    pages_meta,
    run_out,
    summaries,
    users_by_id,
    versions_out,
)
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.ratelimit import get_rate_limiter
from app.core.security import sign_payload
from app.db.models import (
    AuditEvent,
    Comment,
    Document,
    DocumentVersion,
    ExtractedField,
    ExtractionRun,
    IngestionJob,
    Membership,
    Page,
    ReviewEdit,
    StageAttempt,
    TemplateVersion,
)
from app.db.session import get_db
from app.domain import audit, review
from app.domain.lifecycle import delete_document, remove_objects
from app.domain.pipeline import jobs
from app.domain.pipeline.stages import refresh_document_state
from app.domain.uploads import ingest_upload
from app.domain.webhooks import queue_approval_webhook

router = APIRouter(prefix="/api/w/{slug}", tags=["documents"])

SORTS = {
    "created": Document.created_at,
    "updated": Document.updated_at,
    "title": Document.title,
    "priority": Document.priority,
    "flags": Document.flag_count,
    "date": Document.document_date,
}
STATUSES = ("queued", "processing", "needs_review", "ready", "approved", "rejected", "indexed", "failed")


@router.get("/documents", response_model=DocumentList, summary="List documents with filters and pagination")
def list_documents(
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
    status: Annotated[list[str], Query()] = [],  # noqa: B006 - FastAPI query list
    doc_type: Annotated[list[str], Query()] = [],  # noqa: B006
    q: str | None = Query(None, max_length=120),
    assignee: str | None = Query(None, pattern="^(me|none|any)$"),
    flagged: bool | None = None,
    sort: Literal["created", "updated", "title", "priority", "flags", "date"] = "created",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> DocumentList:
    base = select(Document).where(Document.workspace_id == ctx.workspace.id)
    if status:
        base = base.where(Document.status.in_([s for s in status if s in STATUSES]))
    if doc_type:
        base = base.where(Document.doc_type.in_(doc_type))
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        base = base.where(or_(Document.title.ilike(like)))
    if assignee == "me":
        base = base.where(Document.assignee_id == ctx.user.id)
    elif assignee == "none":
        base = base.where(Document.assignee_id.is_(None))
    if flagged is True:
        base = base.where(Document.flag_count > 0)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    col = SORTS[sort]
    ordering = [
        asc(col).nulls_last() if order == "asc" else desc(col).nulls_last(),
        desc(Document.created_at),
        Document.id,
    ]
    docs = db.scalars(base.order_by(*ordering).offset((page - 1) * page_size).limit(page_size)).all()
    counts = dict(
        db.execute(
            select(Document.status, func.count())
            .where(Document.workspace_id == ctx.workspace.id)
            .group_by(Document.status)
        ).all()
    )
    return DocumentList(
        items=summaries(db, list(docs)),
        total=total,
        page=page,
        page_size=page_size,
        counts={s: counts.get(s, 0) for s in STATUSES},
    )


@router.get("/review-queue", response_model=DocumentList, summary="Documents waiting for review, most urgent first")
def review_queue(
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
    assignee: str = Query("any", pattern="^(me|none|any)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
) -> DocumentList:
    base = select(Document).where(
        Document.workspace_id == ctx.workspace.id, Document.status.in_(("needs_review", "ready"))
    )
    if assignee == "me":
        base = base.where(Document.assignee_id == ctx.user.id)
    elif assignee == "none":
        base = base.where(Document.assignee_id.is_(None))
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    docs = db.scalars(
        base.order_by(Document.priority, desc(Document.flag_count), Document.created_at)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    counts = dict(
        db.execute(
            select(Document.status, func.count())
            .where(Document.workspace_id == ctx.workspace.id)
            .group_by(Document.status)
        ).all()
    )
    return DocumentList(
        items=summaries(db, list(docs)),
        total=total,
        page=page,
        page_size=page_size,
        counts={s: counts.get(s, 0) for s in STATUSES},
    )


@router.post("/documents", response_model=UploadOut, status_code=201, summary="Upload PDF or text files")
async def upload(
    ctx: WorkspaceContext = Depends(require("document.upload")),
    db: Session = Depends(get_db),
    files: list[UploadFile] = File(...),
    duplicate_policy: Literal["skip", "new_version"] = Form("skip"),
    document_id: uuid.UUID | None = Form(None),
) -> UploadOut:
    settings = get_settings()
    get_rate_limiter().check("upload", str(ctx.user.id), settings.rate_upload_per_minute)
    if len(files) > settings.upload_max_files:
        raise Unprocessable(f"Upload at most {settings.upload_max_files} files at a time.", code="too_many_files")
    if document_id is not None and len(files) != 1:
        raise Unprocessable("Upload exactly one file when adding a new version.")
    results: list[UploadResultOut] = []
    for f in files:
        data = await f.read(settings.upload_max_bytes + 1)
        res = ingest_upload(
            db,
            workspace=ctx.workspace,
            user=ctx.user,
            filename=f.filename or "untitled",
            data=data,
            duplicate_policy=duplicate_policy,
            target_document_id=document_id,
        )
        db.commit()
        results.append(UploadResultOut(**res.__dict__))
    return UploadOut(
        results=results,
        accepted=sum(r.status == "accepted" for r in results),
        duplicates=sum(r.status == "duplicate" for r in results),
        rejected=sum(r.status == "rejected" for r in results),
    )


def _detail(db: Session, ctx: WorkspaceContext, doc: Document) -> DocumentDetail:
    summary = summaries(db, [doc])[0]
    run = db.get(ExtractionRun, doc.active_run_id) if doc.active_run_id else None
    job_rows = db.scalars(
        select(IngestionJob)
        .where(IngestionJob.document_id == doc.id)
        .order_by(IngestionJob.created_at.desc())
        .limit(10)
    ).all()
    attempts: dict[uuid.UUID, list[StageAttempt]] = {}
    if job_rows:
        for a in db.scalars(
            select(StageAttempt)
            .where(StageAttempt.job_id.in_([j.id for j in job_rows]))
            .order_by(StageAttempt.started_at)
        ):
            attempts.setdefault(a.job_id, []).append(a)
    blockers = (
        [Blocker(**b) for b in review.approval_blockers(db, doc)]
        if run and doc.doc_type in ("invoice", "purchase_order") and doc.status not in ("approved", "rejected")
        else []
    )
    db.rollback()  # approval_blockers re-validates in memory; nothing here should be written
    doc = db.get(Document, doc.id) or doc
    users = users_by_id(db, {doc.approved_by})
    return DocumentDetail(
        **summary.model_dump(),
        classification=doc.classification or {},
        doc_type_source=doc.doc_type_source,
        approved_by=users.get(doc.approved_by) if doc.approved_by else None,
        approved_at=doc.approved_at,
        versions=versions_out(db, doc),
        pages=pages_meta(db, doc.current_version_id),
        run=run_out(db, run, True) if run else None,
        fields=fields_for_run(db, doc.active_run_id),
        blockers=blockers,
        jobs=[job_out(j, attempts.get(j.id, [])) for j in job_rows],
        comment_count=db.scalar(select(func.count()).select_from(Comment).where(Comment.document_id == doc.id)) or 0,
    )


@router.get("/documents/{document_id}", response_model=DocumentDetail, summary="Document with fields and pipeline")
def get_detail(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> DocumentDetail:
    return _detail(db, ctx, get_document(db, ctx, document_id))


@router.get("/documents/{document_id}/pages/{page_no}", response_model=PageOut, summary="Page text and word boxes")
def get_page(
    document_id: uuid.UUID,
    page_no: int,
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
) -> PageOut:
    doc = get_document(db, ctx, document_id)
    p = db.scalar(
        select(Page).where(
            Page.version_id == doc.current_version_id, Page.page_no == page_no, Page.workspace_id == ctx.workspace.id
        )
    )
    if p is None:
        raise NotFound("Page not found.")
    return PageOut(
        page_no=p.page_no,
        width=p.width,
        height=p.height,
        text_source=p.text_source,
        image_width=p.image_width,
        image_height=p.image_height,
        has_image=p.image_key is not None,
        chars=len(p.text),
        text=p.text,
        words=p.words,
    )


def _png(data: bytes) -> Response:
    return Response(
        content=data,
        media_type="image/png",
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get(
    "/documents/{document_id}/pages/{page_no}/image",
    summary="Rendered page image (PNG)",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
def page_image(
    document_id: uuid.UUID,
    page_no: int,
    thumb: bool = False,
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
) -> Response:
    doc = get_document(db, ctx, document_id)
    p = db.scalar(
        select(Page).where(
            Page.version_id == doc.current_version_id, Page.page_no == page_no, Page.workspace_id == ctx.workspace.id
        )
    )
    key = (p.thumb_key if thumb else p.image_key) if p else None
    if not key:
        raise NotFound("No image for this page.")
    return _png(get_storage().get(key))


@router.get(
    "/documents/{document_id}/download",
    response_model=SignedUrlOut,
    summary="Short-lived signed link to the original file",
)
def download_link(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
    version_id: uuid.UUID | None = None,
) -> SignedUrlOut:
    doc = get_document(db, ctx, document_id)
    v = (
        db.get(DocumentVersion, version_id or doc.current_version_id)
        if (version_id or doc.current_version_id)
        else None
    )
    if v is None or v.document_id != doc.id:
        raise NotFound("Version not found.")
    settings = get_settings()
    token = sign_payload(
        settings.secret_key,
        {
            "k": v.storage_key,
            "u": str(ctx.user.id),
            "ct": v.mime,
            "fn": v.original_filename,
            "w": str(ctx.workspace.id),
        },
        settings.signed_url_ttl_seconds,
    )
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="document.download_link",
        entity_type="document",
        entity_id=doc.id,
        data={"version": v.version_no},
    )
    db.commit()
    return SignedUrlOut(
        url=f"/api/files/{token}", expires_at=datetime.now(UTC) + timedelta(seconds=settings.signed_url_ttl_seconds)
    )


@router.patch(
    "/documents/{document_id}", response_model=DocumentSummary, summary="Rename, set type, assign or set priority"
)
def patch_document(
    document_id: uuid.UUID,
    body: DocumentPatchIn,
    ctx: WorkspaceContext = Depends(require("document.assign")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    doc = get_document(db, ctx, document_id, lock=True)
    if body.expected_revision != doc.revision:
        raise Conflict(
            "The document changed since you loaded it.",
            code="stale_revision",
            details={"current_revision": doc.revision},
        )
    changes: dict[str, object] = {}
    if body.title is not None and body.title.strip() != doc.title:
        changes["title"] = [doc.title, body.title.strip()]
        doc.title = body.title.strip()
    if body.doc_type is not None and body.doc_type != doc.doc_type:
        changes["doc_type"] = [doc.doc_type, body.doc_type]
        doc.doc_type = body.doc_type
        doc.doc_type_source = "user"
    if body.clear_assignee and doc.assignee_id:
        changes["assignee"] = [str(doc.assignee_id), None]
        doc.assignee_id = None
    elif body.assignee_id is not None and body.assignee_id != doc.assignee_id:
        member = db.scalar(
            select(Membership).where(
                Membership.workspace_id == ctx.workspace.id, Membership.user_id == body.assignee_id
            )
        )
        if member is None or member.role == "viewer":
            raise Unprocessable("Documents can only be assigned to reviewers or admins of this workspace.")
        changes["assignee"] = [str(doc.assignee_id) if doc.assignee_id else None, str(body.assignee_id)]
        doc.assignee_id = body.assignee_id
    if body.priority is not None and body.priority != doc.priority:
        changes["priority"] = [doc.priority, body.priority]
        doc.priority = body.priority
    if changes:
        doc.revision += 1
        audit.record(
            db,
            workspace_id=ctx.workspace.id,
            actor_id=ctx.user.id,
            action="document.updated",
            entity_type="document",
            entity_id=doc.id,
            data=changes,
        )
    db.commit()
    return summaries(db, [doc])[0]


@router.delete("/documents/{document_id}", status_code=204, summary="Delete a document, its files and index")
def remove(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("document.delete")), db: Session = Depends(get_db)
) -> Response:
    doc = get_document(db, ctx, document_id, lock=True)
    prefixes = delete_document(db, doc, ctx.user, reason="user_request")
    db.commit()
    remove_objects(db, ctx.workspace.id, prefixes)
    return Response(status_code=204)


@router.post("/documents/{document_id}/retry", response_model=JobOut, summary="Retry the failed pipeline job")
def retry(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require("document.reprocess")),
    db: Session = Depends(get_db),
) -> JobOut:
    doc = get_document(db, ctx, document_id, lock=True)
    job = db.scalar(
        select(IngestionJob)
        .where(IngestionJob.document_id == doc.id)
        .order_by(IngestionJob.created_at.desc())
        .with_for_update()
    )
    if job is None or job.status != "failed":
        raise Conflict("Only a failed job can be retried.", code="not_failed")
    jobs.retry(db, job)
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="job.retried",
        entity_type="document",
        entity_id=doc.id,
        data={"job_id": str(job.id), "resume_after": job.completed_stages},
    )
    db.commit()
    return job_out(job)


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=JobOut,
    status_code=202,
    summary="Re-run extraction with a template version",
)
def reprocess(
    document_id: uuid.UUID,
    body: ReprocessIn,
    ctx: WorkspaceContext = Depends(require("document.reprocess")),
    db: Session = Depends(get_db),
) -> JobOut:
    doc = get_document(db, ctx, document_id, lock=True)
    if doc.doc_type not in ("invoice", "purchase_order"):
        raise Unprocessable("Set the document type to invoice or purchase order before reprocessing.")
    if doc.status in ("queued", "processing"):
        raise Conflict("The document is already being processed.", code="busy")
    if body.template_version_id is not None:
        tv = db.get(TemplateVersion, body.template_version_id)
        if tv is None or tv.workspace_id != ctx.workspace.id:
            raise NotFound("Template version not found.")
    if doc.current_version_id is None or not db.scalar(
        select(Page.id).where(Page.version_id == doc.current_version_id)
    ):
        raise Conflict("The document has no parsed pages yet. Retry the failed job instead.")
    job, created = jobs.enqueue_reprocess(db, document=doc, template_version_id=body.template_version_id, user=ctx.user)
    if created:
        doc.status = "queued"
        doc.revision += 1
        audit.record(
            db,
            workspace_id=ctx.workspace.id,
            actor_id=ctx.user.id,
            action="document.reprocess_requested",
            entity_type="document",
            entity_id=doc.id,
            data={"template_version_id": str(body.template_version_id) if body.template_version_id else None},
        )
    db.commit()
    return job_out(job)


@router.get("/documents/{document_id}/runs", response_model=list[RunOut], summary="Extraction runs (newest first)")
def runs(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> list[RunOut]:
    doc = get_document(db, ctx, document_id)
    rows = db.scalars(
        select(ExtractionRun)
        .where(ExtractionRun.document_id == doc.id)
        .order_by(ExtractionRun.created_at.desc())
        .limit(20)
    ).all()
    return [run_out(db, r, r.id == doc.active_run_id) for r in rows]


@router.get("/documents/{document_id}/runs/{run_id}/fields", summary="Fields of an earlier run, for comparison")
def run_fields(
    document_id: uuid.UUID,
    run_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    doc = get_document(db, ctx, document_id)
    run = db.get(ExtractionRun, run_id)
    if run is None or run.document_id != doc.id:
        raise NotFound("Run not found.")
    return [f.model_dump(mode="json") for f in fields_for_run(db, run.id)]


@router.patch(
    "/documents/{document_id}/fields/{field_id}",
    response_model=FieldActionOut,
    summary="Correct, accept, reject or reset a field",
)
def field_action(
    document_id: uuid.UUID,
    field_id: uuid.UUID,
    body: FieldActionIn,
    ctx: WorkspaceContext = Depends(require("document.review")),
    db: Session = Depends(get_db),
) -> FieldActionOut:
    doc = get_document(db, ctx, document_id, lock=True)
    if body.action == "correct":
        f = review.correct_field(db, doc, field_id, ctx.user, body.value, body.reason or "", body.expected_revision)
    else:
        status = {"accept": "accepted", "reject": "rejected", "reset": "pending"}[body.action]
        f = review.set_field_status(db, doc, field_id, ctx.user, status, body.reason, body.expected_revision)
    db.commit()
    blockers = [Blocker(**b) for b in review.approval_blockers(db, doc)]
    db.rollback()
    f = db.get(ExtractedField, f.id) or f
    doc = db.get(Document, doc.id) or doc
    return FieldActionOut(
        field=field_out(f, users_by_id(db, {f.reviewed_by})), document=summaries(db, [doc])[0], blockers=blockers
    )


@router.get(
    "/documents/{document_id}/approval-check", response_model=list[Blocker], summary="What still blocks approval"
)
def approval_check(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> list[Blocker]:
    doc = get_document(db, ctx, document_id)
    out = [Blocker(**b) for b in review.approval_blockers(db, doc)]
    db.rollback()
    return out


@router.post(
    "/documents/{document_id}/approve", response_model=DocumentDetail, summary="Approve (mark ready to export)"
)
def approve(
    document_id: uuid.UUID,
    body: ApproveIn,
    ctx: WorkspaceContext = Depends(require("document.approve")),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    doc = get_document(db, ctx, document_id, lock=True)
    review.approve(db, doc, ctx.user, body.expected_revision, body.accept_remaining)
    queue_approval_webhook(db, ctx.workspace, doc)
    db.commit()
    return _detail(db, ctx, doc)


@router.post("/documents/{document_id}/reject", response_model=DocumentDetail, summary="Reject the document")
def reject(
    document_id: uuid.UUID,
    body: DecisionIn,
    ctx: WorkspaceContext = Depends(require("document.approve")),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    doc = get_document(db, ctx, document_id, lock=True)
    review.reject_document(db, doc, ctx.user, body.reason or "", body.expected_revision)
    db.commit()
    return _detail(db, ctx, doc)


@router.post("/documents/{document_id}/reopen", response_model=DocumentDetail, summary="Reopen for review")
def reopen(
    document_id: uuid.UUID,
    body: DecisionIn,
    ctx: WorkspaceContext = Depends(require("document.approve")),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    doc = get_document(db, ctx, document_id, lock=True)
    review.reopen(db, doc, ctx.user, body.expected_revision, body.reason)
    db.commit()
    return _detail(db, ctx, doc)


@router.get(
    "/documents/{document_id}/history",
    response_model=list[HistoryEntry],
    summary="Field edits and audit events, newest first",
)
def history(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> list[HistoryEntry]:
    doc = get_document(db, ctx, document_id)
    edits = db.scalars(
        select(ReviewEdit).where(ReviewEdit.document_id == doc.id, ReviewEdit.workspace_id == ctx.workspace.id)
    ).all()
    events = db.scalars(
        select(AuditEvent).where(
            AuditEvent.workspace_id == ctx.workspace.id,
            AuditEvent.entity_type == "document",
            AuditEvent.entity_id == str(doc.id),
            ~AuditEvent.action.startswith("field."),
        )
    ).all()
    users = users_by_id(db, {e.actor_id for e in edits} | {e.actor_id for e in events})
    out = [
        HistoryEntry(
            at=e.created_at,
            kind="edit",
            action=e.action,
            actor=users.get(e.actor_id) if e.actor_id else None,
            field_key=e.field_key,
            old_value=e.old_value,
            new_value=e.new_value,
            reason=e.reason,
        )
        for e in edits
    ]
    out += [
        HistoryEntry(
            at=e.created_at,
            kind="audit",
            action=e.action,
            actor=users.get(e.actor_id) if e.actor_id else None,
            data=e.data or {},
        )
        for e in events
    ]
    return sorted(out, key=lambda h: h.at, reverse=True)


@router.get("/documents/{document_id}/comments", response_model=list[CommentOut])
def comments(
    document_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> list[CommentOut]:
    doc = get_document(db, ctx, document_id)
    rows = db.scalars(select(Comment).where(Comment.document_id == doc.id).order_by(Comment.created_at)).all()
    users = users_by_id(db, {c.author_id for c in rows})
    return [
        CommentOut(
            id=c.id, body=c.body, author=users.get(c.author_id) if c.author_id else None, created_at=c.created_at
        )
        for c in rows
    ]


@router.post("/documents/{document_id}/comments", response_model=CommentOut, status_code=201)
def add_comment(
    document_id: uuid.UUID,
    body: CommentIn,
    ctx: WorkspaceContext = Depends(require("document.comment")),
    db: Session = Depends(get_db),
) -> CommentOut:
    doc = get_document(db, ctx, document_id)
    c = Comment(workspace_id=ctx.workspace.id, document_id=doc.id, author_id=ctx.user.id, body=body.body.strip())
    db.add(c)
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="document.commented",
        entity_type="document",
        entity_id=doc.id,
        data={"chars": len(c.body)},
    )
    db.commit()
    return CommentOut(
        id=c.id,
        body=c.body,
        author=UserRef(id=ctx.user.id, display_name=ctx.user.display_name),
        created_at=c.created_at,
    )


@router.post("/documents/{document_id}/refresh", response_model=DocumentSummary, include_in_schema=False)
def refresh(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require("document.reprocess")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    doc = get_document(db, ctx, document_id, lock=True)
    refresh_document_state(db, doc)
    db.commit()
    return summaries(db, [doc])[0]


# ------------------------------------------------------------------ synthetic samples
_CATEGORY_LABEL = {
    "normal": "ordinary invoice",
    "normal_po": "ordinary purchase order",
    "conflicting_totals": "totals that do not reconcile",
    "missing_data": "missing required fields",
    "embedded_instructions": "embedded instruction-like text",
    "ambiguous_dates": "ambiguous numeric dates",
    "noisy_scan": "image-only scan (needs OCR)",
    "policy": "policy document",
    "invalid": "invalid file (expected to be rejected)",
}


def _samples() -> list[dict[str, str]]:
    from app.core.config import REPO_ROOT
    from app.domain.evaluation import CORPUS, load_manifest

    out = [
        {
            "key": i["key"],
            "file": i["file"].split("/")[-1],
            "category": i["category"],
            "doc_type": i["expected"].get("doc_type", "unknown"),
            "description": _CATEGORY_LABEL.get(i["category"], i["category"]),
            "path": str(CORPUS / i["file"]),
        }
        for i in load_manifest()["items"]
    ]
    invalid = REPO_ROOT / "fixtures" / "invalid"
    if invalid.exists():
        out += [
            {
                "key": f"invalid:{p.name}",
                "file": p.name,
                "category": "invalid",
                "doc_type": "unknown",
                "description": _CATEGORY_LABEL["invalid"],
                "path": str(p),
            }
            for p in sorted(invalid.iterdir())
        ]
    golden = REPO_ROOT / "fixtures" / "golden"
    if golden.exists():
        out = [
            {
                "key": f"golden:{p.name}",
                "file": p.name,
                "category": "golden",
                "doc_type": "unknown",
                "description": "golden path document",
                "path": str(p),
            }
            for p in sorted(golden.iterdir())
        ] + out
    return out


@router.get("/samples", summary="Synthetic sample documents that can be added without uploading files")
def list_samples(ctx: WorkspaceContext = Depends(require("document.upload"))) -> list[dict[str, str]]:
    return [{k: v for k, v in s.items() if k != "path"} for s in _samples()]


class SampleIn(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=10)
    duplicate_policy: Literal["skip", "new_version"] = "skip"


@router.post("/samples", response_model=UploadOut, status_code=201, summary="Add synthetic samples to the workspace")
def add_samples(
    body: SampleIn, ctx: WorkspaceContext = Depends(require("document.upload")), db: Session = Depends(get_db)
) -> UploadOut:
    from pathlib import Path

    known = {s["key"]: s for s in _samples()}
    results: list[UploadResultOut] = []
    for key in body.keys:
        s = known.get(key)
        if s is None:
            raise NotFound(f"Unknown sample '{key}'.")
        p = Path(s["path"])
        res = ingest_upload(
            db,
            workspace=ctx.workspace,
            user=ctx.user,
            filename=p.name,
            data=p.read_bytes(),
            duplicate_policy=body.duplicate_policy,
        )
        db.commit()
        results.append(UploadResultOut(**res.__dict__))
    return UploadOut(
        results=results,
        accepted=sum(r.status == "accepted" for r in results),
        duplicates=sum(r.status == "duplicate" for r in results),
        rejected=sum(r.status == "rejected" for r in results),
    )
