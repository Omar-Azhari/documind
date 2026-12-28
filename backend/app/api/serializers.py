"""ORM -> API model conversion, batched to avoid N+1 queries on list pages."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.schemas import (
    DocumentSummary,
    FieldOut,
    FlagOut,
    JobOut,
    PageMeta,
    Progress,
    RunOut,
    StageAttemptOut,
    UserRef,
    VersionOut,
)
from app.db.models import (
    Document,
    DocumentVersion,
    ExtractedField,
    ExtractionRun,
    IngestionJob,
    Page,
    StageAttempt,
    TemplateVersion,
    User,
)
from app.domain.pipeline.jobs import progress


def users_by_id(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, UserRef]:
    clean = {i for i in ids if i}
    if not clean:
        return {}
    return {
        u.id: UserRef(id=u.id, display_name=u.display_name) for u in db.scalars(select(User).where(User.id.in_(clean)))
    }


def job_out(job: IngestionJob, attempts: list[StageAttempt] | None = None) -> JobOut:
    return JobOut(
        id=job.id,
        kind=job.kind,
        status=job.status,
        stages=list(job.stages),
        completed_stages=list(job.completed_stages),
        current_stage=job.current_stage,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        next_run_at=job.next_run_at,
        heartbeat_at=job.heartbeat_at,
        last_error_code=job.last_error_code,
        last_error=job.last_error,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        progress=Progress(**progress(job)),
        stage_attempts=[StageAttemptOut.model_validate(a) for a in (attempts or [])],
    )


def latest_jobs(db: Session, doc_ids: list[uuid.UUID]) -> dict[uuid.UUID, IngestionJob]:
    if not doc_ids:
        return {}
    sub = (
        select(IngestionJob.document_id, func.max(IngestionJob.created_at).label("mx"))
        .where(IngestionJob.document_id.in_(doc_ids), IngestionJob.kind.in_(("ingest", "reprocess")))
        .group_by(IngestionJob.document_id)
        .subquery()
    )
    rows = db.scalars(
        select(IngestionJob).join(
            sub, (IngestionJob.document_id == sub.c.document_id) & (IngestionJob.created_at == sub.c.mx)
        )
    )
    return {j.document_id: j for j in rows if j.document_id}


def summaries(db: Session, docs: list[Document]) -> list[DocumentSummary]:
    ids = [d.id for d in docs]
    versions = (
        {
            v.id: v
            for v in db.scalars(
                select(DocumentVersion).where(
                    DocumentVersion.id.in_({d.current_version_id for d in docs if d.current_version_id})
                )
            )
        }
        if docs
        else {}
    )
    jobs = latest_jobs(db, ids)
    users = users_by_id(db, {d.assignee_id for d in docs} | {d.created_by for d in docs})
    low: dict[uuid.UUID, int] = {}
    run_ids = [d.active_run_id for d in docs if d.active_run_id]
    if run_ids:
        for doc_id, n in db.execute(
            select(ExtractedField.document_id, func.count())
            .where(
                ExtractedField.run_id.in_(run_ids),
                ExtractedField.review_status == "pending",
                ExtractedField.confidence < 0.6,
            )
            .group_by(ExtractedField.document_id)
        ):
            low[doc_id] = n
    out = []
    for d in docs:
        v = versions.get(d.current_version_id) if d.current_version_id else None
        job = jobs.get(d.id)
        out.append(
            DocumentSummary(
                id=d.id,
                title=d.title,
                doc_type=d.doc_type,
                status=d.status,
                flag_count=d.flag_count,
                flags=[
                    FlagOut(**{k: f.get(k) for k in ("code", "severity", "message", "field", "source")})
                    for f in (d.flags or [])
                ],
                priority=d.priority,
                document_date=d.document_date,
                created_at=d.created_at,
                updated_at=d.updated_at,
                revision=d.revision,
                page_count=v.page_count if v else None,
                mime=v.mime if v else None,
                size_bytes=v.size_bytes if v else None,
                version_no=v.version_no if v else None,
                assignee=users.get(d.assignee_id) if d.assignee_id else None,
                uploaded_by=users.get(d.created_by) if d.created_by else None,
                low_confidence_fields=low.get(d.id, 0),
                job=job_out(job) if job else None,
            )
        )
    return out


def field_out(f: ExtractedField, users: dict[uuid.UUID, UserRef]) -> FieldOut:
    return FieldOut(
        id=f.id,
        key=f.field_key,
        label=f.label,
        value_type=f.value_type,
        required=f.required,
        position=f.position,
        value=f.current_value,
        raw_value=f.raw_value,
        raw_text=f.raw_text,
        review_status=f.review_status,
        confidence=float(f.confidence) if f.confidence is not None else None,
        confidence_basis=f.confidence_basis or [],
        evidence=f.evidence,
        alternatives=f.alternatives or [],
        issues=f.issues or [],
        revision=f.revision,
        reviewed_by=users.get(f.reviewed_by) if f.reviewed_by else None,
        reviewed_at=f.reviewed_at,
    )


def fields_for_run(db: Session, run_id: uuid.UUID | None) -> list[FieldOut]:
    if run_id is None:
        return []
    fields = db.scalars(
        select(ExtractedField).where(ExtractedField.run_id == run_id).order_by(ExtractedField.position)
    ).all()
    users = users_by_id(db, {f.reviewed_by for f in fields})
    return [field_out(f, users) for f in fields]


def run_out(db: Session, run: ExtractionRun, active: bool) -> RunOut:
    tv = db.get(TemplateVersion, run.template_version_id) if run.template_version_id else None
    return RunOut(
        id=run.id,
        provider=run.provider,
        provider_version=run.provider_version,
        template_version_id=run.template_version_id,
        template_version_no=tv.version_no if tv else None,
        config=run.config,
        document_issues=run.document_issues,
        signals=run.signals,
        duration_ms=run.duration_ms,
        created_at=run.created_at,
        is_active=active,
    )


def versions_out(db: Session, doc: Document) -> list[VersionOut]:
    versions = db.scalars(
        select(DocumentVersion).where(DocumentVersion.document_id == doc.id).order_by(DocumentVersion.version_no.desc())
    ).all()
    users = users_by_id(db, {v.created_by for v in versions})
    return [
        VersionOut(
            id=v.id,
            version_no=v.version_no,
            original_filename=v.original_filename,
            mime=v.mime,
            size_bytes=v.size_bytes,
            checksum_sha256=v.checksum_sha256,
            page_count=v.page_count,
            created_at=v.created_at,
            created_by=users.get(v.created_by) if v.created_by else None,
            pdf_info={k: val for k, val in (v.pdf_info or {}).items() if k != "warnings"},
        )
        for v in versions
    ]


def pages_meta(db: Session, version_id: uuid.UUID | None) -> list[PageMeta]:
    if version_id is None:
        return []
    rows = db.execute(
        select(
            Page.page_no,
            Page.width,
            Page.height,
            Page.text_source,
            Page.image_width,
            Page.image_height,
            Page.image_key,
            func.length(Page.text),
        )
        .where(Page.version_id == version_id)
        .order_by(Page.page_no)
    ).all()
    return [
        PageMeta(
            page_no=r[0],
            width=r[1],
            height=r[2],
            text_source=r[3],
            image_width=r[4],
            image_height=r[5],
            has_image=r[6] is not None,
            chars=r[7] or 0,
        )
        for r in rows
    ]


def jsonable(v: Any) -> Any:
    return v
