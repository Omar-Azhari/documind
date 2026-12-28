"""Search, Q&A, exports, templates, evaluations, settings, members, integrations and audit."""

from __future__ import annotations

import secrets
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import WorkspaceContext, require
from app.api.permissions import matrix
from app.api.schemas import (
    AnswerOut,
    AskIn,
    CitationOut,
    EvalItemOut,
    EvalRunOut,
    ExportIn,
    ExportOut,
    ExportPreviewIn,
    IntegrationIn,
    MemberOut,
    MemberPatchIn,
    SearchOut,
    SettingsPatchIn,
    SignedUrlOut,
    TemplateOut,
    TemplatePublishIn,
    TemplateVersionOut,
)
from app.api.serializers import users_by_id
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, Unprocessable
from app.core.ratelimit import get_rate_limiter
from app.core.security import sign_payload
from app.db.models import (
    Answer,
    AuditEvent,
    Citation,
    Document,
    EvalDataset,
    EvalItemResult,
    EvalRun,
    Export,
    ExtractionRun,
    IngestionJob,
    Integration,
    Membership,
    Question,
    SandboxReceipt,
    Template,
    TemplateVersion,
    User,
    WebhookDelivery,
    WorkerHeartbeat,
)
from app.db.session import get_db
from app.domain import audit, exports, qa
from app.domain.evaluation import create_run, load_manifest
from app.domain.lifecycle import purge, purge_candidates, retention_days
from app.domain.pipeline.jobs import _after_commit_notify, _insert_job
from app.domain.pipeline.stages import workspace_prefs
from app.domain.search import SearchFilters, search
from app.domain.template_store import publish_version
from app.domain.templates import TemplateSchema, example_output
from app.domain.webhooks import KIND as WEBHOOK_KIND
from app.domain.webhooks import validate_url

router = APIRouter(prefix="/api/w/{slug}")


# ------------------------------------------------------------------ search and Q&A
@router.get("/search", response_model=SearchOut, tags=["search"], summary="Ranked passages with page citations")
def search_route(
    ctx: WorkspaceContext = Depends(require("search.use")),
    db: Session = Depends(get_db),
    q: str = Query(..., min_length=1, max_length=300),
    mode: Literal["hybrid", "lexical", "vector"] = "hybrid",
    doc_type: Annotated[list[str], Query()] = [],  # noqa: B006
    status: Annotated[list[str], Query()] = [],  # noqa: B006
    date_from: date | None = None,
    date_to: date | None = None,
    document_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1, le=20),
    page_size: int = Query(10, ge=1, le=25),
) -> SearchOut:
    get_rate_limiter().check("search", str(ctx.user.id), get_settings().rate_search_per_minute)
    started = time.monotonic()
    res = search(
        db,
        ctx.workspace.id,
        q,
        SearchFilters(doc_type, status, date_from, date_to, document_id),
        mode,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    for r in res["results"]:
        r.pop("text", None)
    return SearchOut(**res, embedding=get_settings().embeddings_label, took_ms=int((time.monotonic() - started) * 1000))


def _answer_out(db: Session, a: Answer) -> AnswerOut:
    q = db.get(Question, a.question_id)
    cits = db.scalars(select(Citation).where(Citation.answer_id == a.id).order_by(Citation.label)).all()
    titles = (
        dict(
            db.execute(
                select(Document.id, Document.title).where(
                    Document.id.in_({c.document_id for c in cits if c.document_id})
                )
            ).all()
        )
        if cits
        else {}
    )
    return AnswerOut(
        id=a.id,
        question=q.text if q else "",
        status=a.status,
        text=a.text,
        parts=a.parts,
        citations=[
            CitationOut(
                label=c.label,
                document_id=c.document_id,
                document_title=titles.get(c.document_id) if c.document_id else None,
                page=c.page_no,
                quote=c.quote,
                start=c.start_offset,
                end=c.end_offset,
                valid=c.valid,
                invalid_reason=c.invalid_reason,
            )
            for c in cits
        ],
        latency_ms=a.latency_ms,
        retrieval=a.retrieval,
        created_at=a.created_at,
    )


@router.post("/ask", response_model=AnswerOut, tags=["search"], summary="Cited answer or abstention")
def ask_route(
    body: AskIn, ctx: WorkspaceContext = Depends(require("search.use")), db: Session = Depends(get_db)
) -> AnswerOut:
    get_rate_limiter().check("ask", str(ctx.user.id), get_settings().rate_ask_per_minute)
    answer = qa.ask(
        db,
        ctx.workspace,
        ctx.user,
        body.question,
        SearchFilters(doc_types=body.doc_types, document_id=body.document_id),
    )
    db.commit()
    return _answer_out(db, answer)


@router.get("/answers", response_model=list[AnswerOut], tags=["search"], summary="Recent questions in this workspace")
def answers(
    ctx: WorkspaceContext = Depends(require("search.use")),
    db: Session = Depends(get_db),
    limit: int = Query(10, ge=1, le=50),
) -> list[AnswerOut]:
    rows = db.scalars(
        select(Answer)
        .join(Question, Question.id == Answer.question_id)
        .where(Answer.workspace_id == ctx.workspace.id, Question.user_id == ctx.user.id)
        .order_by(Answer.created_at.desc())
        .limit(limit)
    ).all()
    return [_answer_out(db, a) for a in rows]


# ------------------------------------------------------------------ exports
@router.post("/exports/preview", tags=["exports"], summary="What an export would contain")
def export_preview(
    body: ExportPreviewIn, ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return exports.preview(db, ctx.workspace, body.document_ids or None)


def _export_out(db: Session, e: Export, created: bool = False) -> ExportOut:
    users = users_by_id(db, {e.requested_by})
    return ExportOut(
        id=e.id,
        format=e.format,
        status=e.status,
        row_count=e.row_count,
        document_count=len(e.document_ids or []),
        checksum_sha256=e.checksum_sha256,
        created_at=e.created_at,
        requested_by=users.get(e.requested_by) if e.requested_by else None,
        created=created,
    )


@router.post("/exports", response_model=ExportOut, tags=["exports"], summary="Export approved data (idempotent)")
def export_create(
    body: ExportIn,
    ctx: WorkspaceContext = Depends(require("export.create")),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key", max_length=120),
) -> ExportOut:
    export, created = exports.create_export(
        db, ctx.workspace, ctx.user, body.document_ids or None, body.format, idempotency_key
    )
    db.commit()
    return _export_out(db, export, created)


@router.get("/exports", response_model=list[ExportOut], tags=["exports"])
def export_list(
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
) -> list[ExportOut]:
    rows = db.scalars(
        select(Export).where(Export.workspace_id == ctx.workspace.id).order_by(Export.created_at.desc()).limit(limit)
    ).all()
    return [_export_out(db, e) for e in rows]


@router.get("/exports/{export_id}/download", response_model=SignedUrlOut, tags=["exports"])
def export_download(
    export_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("export.create")), db: Session = Depends(get_db)
) -> SignedUrlOut:
    e = db.scalar(select(Export).where(Export.id == export_id, Export.workspace_id == ctx.workspace.id))
    if e is None or not e.storage_key:
        raise NotFound("Export not found.")
    s = get_settings()
    stamp = (e.created_at or datetime.now(UTC)).strftime("%Y%m%d-%H%M")
    token = sign_payload(
        s.secret_key,
        {
            "k": e.storage_key,
            "u": str(ctx.user.id),
            "w": str(ctx.workspace.id),
            "ct": "text/csv" if e.format == "csv" else "application/json",
            "fn": f"documind-export-{stamp}.{e.format}",
        },
        s.signed_url_ttl_seconds,
    )
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="export.downloaded",
        entity_type="export",
        entity_id=e.id,
    )
    db.commit()
    return SignedUrlOut(
        url=f"/api/files/{token}", expires_at=datetime.now(UTC) + timedelta(seconds=s.signed_url_ttl_seconds)
    )


# ------------------------------------------------------------------ templates
def _template_out(db: Session, t: Template) -> TemplateOut:
    versions = db.scalars(
        select(TemplateVersion).where(TemplateVersion.template_id == t.id).order_by(TemplateVersion.version_no.desc())
    ).all()
    users = users_by_id(db, {v.created_by for v in versions})
    current = next((v for v in versions if v.id == t.current_version_id), None)
    older = (
        db.scalar(
            select(func.count(func.distinct(Document.id)))
            .join(ExtractionRun, ExtractionRun.id == Document.active_run_id)
            .where(
                Document.workspace_id == t.workspace_id,
                Document.doc_type == t.doc_type,
                ExtractionRun.template_version_id != t.current_version_id,
            )
        )
        or 0
    )
    schema = TemplateSchema.model_validate(current.schema) if current else None
    return TemplateOut(
        id=t.id,
        doc_type=t.doc_type,
        name=t.name,
        current_version_no=current.version_no if current else None,
        versions=[
            TemplateVersionOut(
                id=v.id,
                version_no=v.version_no,
                schema_def=v.schema,
                notes=v.notes,
                created_at=v.created_at,
                created_by=users.get(v.created_by) if v.created_by else None,
                is_current=v.id == t.current_version_id,
            )
            for v in versions
        ],
        example_output=example_output(schema) if schema else {},
        documents_on_older_versions=older,
    )


@router.get("/templates", response_model=list[TemplateOut], tags=["templates"])
def templates(
    ctx: WorkspaceContext = Depends(require("template.read")), db: Session = Depends(get_db)
) -> list[TemplateOut]:
    rows = db.scalars(
        select(Template).where(Template.workspace_id == ctx.workspace.id).order_by(Template.doc_type)
    ).all()
    return [_template_out(db, t) for t in rows]


@router.post("/templates/validate", tags=["templates"], summary="Validate a schema without publishing")
def template_validate(
    body: TemplatePublishIn, ctx: WorkspaceContext = Depends(require("template.read"))
) -> dict[str, Any]:
    try:
        schema = TemplateSchema.model_validate(body.schema_def)
    except ValidationError as exc:
        return {
            "valid": False,
            "errors": [
                {"loc": ".".join(str(x) for x in e["loc"]), "message": e["msg"]} for e in exc.errors(include_url=False)
            ],
        }
    return {"valid": True, "errors": [], "example_output": example_output(schema)}


@router.post("/templates/{template_id}/versions", response_model=TemplateOut, status_code=201, tags=["templates"])
def template_publish(
    template_id: uuid.UUID,
    body: TemplatePublishIn,
    ctx: WorkspaceContext = Depends(require("template.edit")),
    db: Session = Depends(get_db),
) -> TemplateOut:
    t = db.scalar(
        select(Template).where(Template.id == template_id, Template.workspace_id == ctx.workspace.id).with_for_update()
    )
    if t is None:
        raise NotFound("Template not found.")
    try:
        publish_version(db, t, body.schema_def, body.notes, ctx.user)
    except ValidationError as exc:
        raise Unprocessable(
            "The schema is not valid.",
            code="invalid_schema",
            details=[
                {"loc": ".".join(str(x) for x in e["loc"]), "message": e["msg"]} for e in exc.errors(include_url=False)
            ],
        ) from exc
    except ValueError as exc:
        raise Unprocessable(str(exc), code="invalid_schema") from exc
    db.commit()
    return _template_out(db, t)


# ------------------------------------------------------------------ evaluations
@router.get("/evaluations", tags=["evaluations"], summary="Dataset and recent runs")
def evaluations(
    ctx: WorkspaceContext = Depends(require("evaluation.read")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    manifest = load_manifest()
    ds = db.scalar(
        select(EvalDataset).where(EvalDataset.name == manifest["name"], EvalDataset.version == manifest["version"])
    )
    runs = db.scalars(select(EvalRun).order_by(EvalRun.started_at.desc()).limit(20)).all()
    cats: dict[str, int] = {}
    for i in manifest["items"]:
        cats[i["category"]] = cats.get(i["category"], 0) + 1
    return {
        "dataset": {
            "name": manifest["name"],
            "version": manifest["version"],
            "checksum": manifest["checksum"],
            "description": manifest.get("description"),
            "items": len(manifest["items"]),
            "categories": cats,
            "retrieval_queries": len(manifest["retrieval_queries"]),
            "qa_queries": len(manifest["qa_queries"]),
            "normalisation": manifest.get("normalisation"),
            "registered": ds is not None,
        },
        "runs": [EvalRunOut.model_validate(r).model_dump(mode="json") for r in runs],
    }


@router.get("/evaluations/runs/{run_id}", response_model=EvalRunOut, tags=["evaluations"])
def evaluation_run(
    run_id: uuid.UUID, ctx: WorkspaceContext = Depends(require("evaluation.read")), db: Session = Depends(get_db)
) -> EvalRunOut:
    run = db.get(EvalRun, run_id)
    if run is None:
        raise NotFound("Run not found.")
    return EvalRunOut.model_validate(run)


@router.get("/evaluations/runs/{run_id}/items", response_model=list[EvalItemOut], tags=["evaluations"])
def evaluation_items(
    run_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require("evaluation.read")),
    db: Session = Depends(get_db),
    kind: str | None = None,
    outcome: str | None = None,
    failures_only: bool = False,
) -> list[EvalItemOut]:
    q = select(EvalItemResult).where(EvalItemResult.run_id == run_id)
    if kind:
        q = q.where(EvalItemResult.kind == kind)
    if outcome:
        q = q.where(EvalItemResult.outcome == outcome)
    if failures_only:
        q = q.where(EvalItemResult.outcome != "correct")
    return [
        EvalItemOut.model_validate(r)
        for r in db.scalars(q.order_by(EvalItemResult.kind, EvalItemResult.item_key, EvalItemResult.field_key))
    ]


@router.post(
    "/evaluations/runs",
    response_model=EvalRunOut,
    status_code=202,
    tags=["evaluations"],
    summary="Queue an evaluation run on the worker",
)
def evaluation_start(
    ctx: WorkspaceContext = Depends(require("evaluation.run")), db: Session = Depends(get_db)
) -> EvalRunOut:
    active = db.scalar(select(EvalRun).where(EvalRun.status.in_(("queued", "running"))))
    if active is not None:
        raise Conflict("An evaluation run is already in progress.", code="eval_running")
    run = create_run(db, f"user:{ctx.user.display_name}")
    _insert_job(
        db,
        {
            "workspace_id": ctx.workspace.id,
            "kind": "evaluation",
            "stages": ["evaluate"],
            "max_attempts": 1,
            "priority": 3,
            "idempotency_key": f"eval:{run.id}",
            "options": {"run_id": str(run.id)},
            "created_by": ctx.user.id,
        },
    )
    _after_commit_notify(db)
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="evaluation.started",
        entity_type="eval_run",
        entity_id=run.id,
    )
    db.commit()
    return EvalRunOut.model_validate(run)


# ------------------------------------------------------------------ settings, members, audit
def _providers() -> dict[str, Any]:
    s = get_settings()
    from app.adapters.ocr import get_ocr

    return {
        "extraction": {"provider": "deterministic", "label": "Layout rules (rules-2026.12)"},
        "embeddings": {"provider": s.embeddings_provider, "label": s.embeddings_label},
        "ocr": {"provider": s.ocr_provider, "available": get_ocr().name != "none", "engine": get_ocr().name},
        "storage": s.storage_backend,
        "queue": "redis doorbell + postgres ledger" if s.redis_url else "postgres polling",
    }


@router.get("/settings", tags=["settings"], summary="Workspace settings, providers and permissions")
def get_settings_route(
    ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    prefs = workspace_prefs(ctx.workspace)
    workers = db.scalars(select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_seen_at.desc()).limit(5)).all()
    now = datetime.now(UTC)
    return {
        "workspace": {"slug": ctx.workspace.slug, "name": ctx.workspace.name},
        "role": ctx.role,
        "permissions": matrix(),
        "preferences": {**prefs, "retention_days": retention_days(ctx.workspace)},
        "retention": {
            "days": retention_days(ctx.workspace),
            "documents_past_retention": len(purge_candidates(db, ctx.workspace)),
        },
        "providers": _providers(),
        "limits": {
            "upload_max_mb": get_settings().upload_max_bytes // (1024 * 1024),
            "upload_max_files": get_settings().upload_max_files,
            "pdf_max_pages": get_settings().pdf_max_pages,
            "parse_timeout_seconds": get_settings().parse_timeout_seconds,
        },
        "workers": [
            {
                "worker_id": w.worker_id,
                "status": w.status,
                "last_seen_seconds": int((now - w.last_seen_at).total_seconds()),
            }
            for w in workers
        ],
    }


@router.patch("/settings", tags=["settings"])
def patch_settings(
    body: SettingsPatchIn, ctx: WorkspaceContext = Depends(require("settings.edit")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True)
    if not changes:
        return {"changed": {}}
    ws = ctx.workspace
    db.add(ws)
    ws.settings = {**(ws.settings or {}), **changes}
    audit.record(
        db,
        workspace_id=ws.id,
        actor_id=ctx.user.id,
        action="settings.updated",
        entity_type="workspace",
        entity_id=ws.id,
        data=changes,
    )
    db.commit()
    return {"changed": changes}


@router.post("/retention/purge", tags=["settings"], summary="Delete documents older than the retention period")
def retention_purge(
    dry_run: bool = True, ctx: WorkspaceContext = Depends(require("retention.purge")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return purge(db, ctx.workspace, ctx.user, dry_run)


@router.get("/members", response_model=list[MemberOut], tags=["settings"])
def members(
    ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> list[MemberOut]:
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == ctx.workspace.id)
        .order_by(User.display_name)
    ).all()
    return [
        MemberOut(
            user_id=u.id,
            display_name=u.display_name,
            email=u.email if ctx.can("members.manage") else "hidden",
            role=m.role,
            joined_at=m.created_at,
        )
        for m, u in rows
    ]


@router.patch("/members/{user_id}", response_model=MemberOut, tags=["settings"])
def patch_member(
    user_id: uuid.UUID,
    body: MemberPatchIn,
    ctx: WorkspaceContext = Depends(require("members.manage")),
    db: Session = Depends(get_db),
) -> MemberOut:
    m = db.scalar(
        select(Membership)
        .where(Membership.workspace_id == ctx.workspace.id, Membership.user_id == user_id)
        .with_for_update()
    )
    if m is None:
        raise NotFound("Member not found.")
    if m.role == "admin" and body.role != "admin":
        admins = (
            db.scalar(
                select(func.count())
                .select_from(Membership)
                .where(Membership.workspace_id == ctx.workspace.id, Membership.role == "admin")
            )
            or 0
        )
        if admins <= 1:
            raise Conflict("A workspace needs at least one admin.", code="last_admin")
    old = m.role
    m.role = body.role
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="member.role_changed",
        entity_type="user",
        entity_id=user_id,
        data={"from": old, "to": body.role},
    )
    db.commit()
    u = db.get(User, user_id)
    assert u is not None
    return MemberOut(user_id=u.id, display_name=u.display_name, email=u.email, role=m.role, joined_at=m.created_at)


@router.get("/audit", tags=["settings"], summary="Workspace audit log (append-only)")
def audit_log(
    ctx: WorkspaceContext = Depends(require("audit.read")),
    db: Session = Depends(get_db),
    action: str | None = Query(None, max_length=60),
    before_id: int | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    q = select(AuditEvent).where(AuditEvent.workspace_id == ctx.workspace.id)
    if action:
        q = q.where(AuditEvent.action.startswith(action))
    if before_id:
        q = q.where(AuditEvent.id < before_id)
    rows = db.scalars(q.order_by(AuditEvent.id.desc()).limit(limit)).all()
    users = users_by_id(db, {r.actor_id for r in rows})
    return {
        "items": [
            {
                "id": r.id,
                "at": r.created_at.isoformat(),
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "actor": users[r.actor_id].model_dump(mode="json") if r.actor_id in users else None,
                "data": r.data,
                "request_id": r.request_id,
            }
            for r in rows
        ],
        "next_before_id": rows[-1].id if len(rows) == limit else None,
    }


# ------------------------------------------------------------------ integrations
@router.get("/integrations", tags=["integrations"])
def integrations(
    ctx: WorkspaceContext = Depends(require("document.read")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    integ = db.scalar(
        select(Integration).where(Integration.workspace_id == ctx.workspace.id, Integration.kind == WEBHOOK_KIND)
    )
    deliveries = (
        db.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.workspace_id == ctx.workspace.id)
            .order_by(WebhookDelivery.created_at.desc())
            .limit(10)
        ).all()
        if integ
        else []
    )
    receipts = db.scalars(
        select(SandboxReceipt)
        .where(SandboxReceipt.workspace_slug == ctx.workspace.slug)
        .order_by(SandboxReceipt.received_at.desc())
        .limit(10)
    ).all()
    return {
        "accounting_sandbox": {
            "enabled": bool(integ and integ.enabled),
            "url": integ.config.get("url") if integ else None,
            "secret_set": bool(integ and integ.secret),
            "allowed_hosts": get_settings().webhook_allowed_hosts,
            "suggested_url": f"{get_settings().api_base_url}/api/sandbox/accounting/receive",
            "note": "Sandbox only. Approved documents are sent to a local receiver; nothing is posted to an "
            "accounting system.",
        },
        "deliveries": [
            {
                "id": str(d.id),
                "event": d.event,
                "status": d.status,
                "attempts": d.attempts,
                "response_code": d.response_code,
                "error": d.error,
                "created_at": d.created_at.isoformat(),
            }
            for d in deliveries
        ],
        "receipts": [
            {
                "id": str(r.id),
                "event": r.event,
                "signature_valid": r.signature_valid,
                "note": r.note,
                "received_at": r.received_at.isoformat(),
                "reference": ((r.body.get("document") or {}).get("document") or {}).get("title"),
            }
            for r in receipts
        ],
    }


@router.put("/integrations/accounting-sandbox", tags=["integrations"])
def put_integration(
    body: IntegrationIn, ctx: WorkspaceContext = Depends(require("settings.edit")), db: Session = Depends(get_db)
) -> dict[str, Any]:
    url = validate_url(body.url)
    integ = db.scalar(
        select(Integration)
        .where(Integration.workspace_id == ctx.workspace.id, Integration.kind == WEBHOOK_KIND)
        .with_for_update()
    )
    created = integ is None
    if integ is None:
        integ = Integration(
            workspace_id=ctx.workspace.id,
            kind=WEBHOOK_KIND,
            name="Accounting sandbox",
            config={},
            secret=secrets.token_hex(24),
            enabled=body.enabled,
        )
        db.add(integ)
    integ.config = {**(integ.config or {}), "url": url}
    integ.enabled = body.enabled
    audit.record(
        db,
        workspace_id=ctx.workspace.id,
        actor_id=ctx.user.id,
        action="integration.updated",
        entity_type="integration",
        entity_id=WEBHOOK_KIND,
        data={"enabled": body.enabled, "url": url, "created": created},
    )
    db.commit()
    return {"enabled": integ.enabled, "url": url, "secret_set": True}


@router.get("/jobs", tags=["documents"], summary="Recent pipeline jobs in this workspace")
def recent_jobs(
    ctx: WorkspaceContext = Depends(require("document.read")),
    db: Session = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(IngestionJob)
        .where(IngestionJob.workspace_id == ctx.workspace.id)
        .order_by(IngestionJob.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": str(j.id),
            "kind": j.kind,
            "status": j.status,
            "document_id": str(j.document_id) if j.document_id else None,
            "attempts": j.attempts,
            "current_stage": j.current_stage,
            "last_error_code": j.last_error_code,
            "created_at": j.created_at.isoformat(),
        }
        for j in rows
    ]
