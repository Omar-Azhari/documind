"""Typed API contract. The frontend's TypeScript types are generated from the OpenAPI document built from these."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class WorkspaceRef(Out):
    slug: str
    name: str
    role: str


class MeOut(Out):
    id: uuid.UUID
    email: str
    display_name: str
    csrf_token: str
    session_expires_at: datetime
    workspaces: list[WorkspaceRef]


class UserRef(Out):
    id: uuid.UUID
    display_name: str


class FlagOut(Out):
    code: str
    severity: str
    message: str
    field: str | None = None
    source: str | None = None


class StageAttemptOut(Out):
    stage: str
    attempt_no: int
    status: str
    worker_id: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    error_code: str | None
    error: str | None
    details: dict[str, Any]


class Progress(Out):
    completed: int
    total: int
    percent: int
    current_stage: str | None


class JobOut(Out):
    id: uuid.UUID
    kind: str
    status: str
    stages: list[str]
    completed_stages: list[str]
    current_stage: str | None
    attempts: int
    max_attempts: int
    next_run_at: datetime
    heartbeat_at: datetime | None
    last_error_code: str | None
    last_error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    progress: Progress
    stage_attempts: list[StageAttemptOut] = []


class DocumentSummary(Out):
    id: uuid.UUID
    title: str
    doc_type: str
    status: str
    flag_count: int
    flags: list[FlagOut]
    priority: int
    document_date: date | None
    created_at: datetime
    updated_at: datetime
    revision: int
    page_count: int | None
    mime: str | None
    size_bytes: int | None
    version_no: int | None
    assignee: UserRef | None
    uploaded_by: UserRef | None
    low_confidence_fields: int
    job: JobOut | None


class DocumentList(Out):
    items: list[DocumentSummary]
    total: int
    page: int
    page_size: int
    counts: dict[str, int]


class VersionOut(Out):
    id: uuid.UUID
    version_no: int
    original_filename: str
    mime: str
    size_bytes: int
    checksum_sha256: str
    page_count: int | None
    created_at: datetime
    created_by: UserRef | None
    pdf_info: dict[str, Any]


class PageMeta(Out):
    page_no: int
    width: float | None
    height: float | None
    text_source: str
    image_width: int | None
    image_height: int | None
    has_image: bool
    chars: int


class PageOut(PageMeta):
    text: str
    words: list[dict[str, Any]]


class FieldOut(Out):
    id: uuid.UUID
    key: str
    label: str
    value_type: str
    required: bool
    position: int
    value: Any
    raw_value: Any
    raw_text: str | None
    review_status: str
    confidence: float | None
    confidence_basis: list[dict[str, Any]]
    evidence: dict[str, Any] | None
    alternatives: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    revision: int
    reviewed_by: UserRef | None
    reviewed_at: datetime | None


class RunOut(Out):
    id: uuid.UUID
    provider: str
    provider_version: str
    template_version_id: uuid.UUID | None
    template_version_no: int | None
    config: dict[str, Any]
    document_issues: list[dict[str, Any]]
    signals: dict[str, Any]
    duration_ms: int | None
    created_at: datetime
    is_active: bool


class Blocker(Out):
    code: str
    field: str | None = None
    message: str


class DocumentDetail(DocumentSummary):
    classification: dict[str, Any]
    doc_type_source: str
    approved_by: UserRef | None
    approved_at: datetime | None
    versions: list[VersionOut]
    pages: list[PageMeta]
    run: RunOut | None
    fields: list[FieldOut]
    blockers: list[Blocker]
    jobs: list[JobOut]
    comment_count: int


class UploadResultOut(Out):
    filename: str
    status: Literal["accepted", "duplicate", "rejected"]
    code: str | None = None
    message: str | None = None
    document_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None


class UploadOut(Out):
    results: list[UploadResultOut]
    accepted: int
    duplicates: int
    rejected: int


class FieldActionIn(BaseModel):
    action: Literal["correct", "accept", "reject", "reset"]
    value: Any = None
    reason: str | None = Field(default=None, max_length=500)
    expected_revision: int = Field(description="The field's `revision` as last read (field-level optimistic lock).")


class FieldActionOut(Out):
    field: FieldOut
    document: DocumentSummary
    blockers: list[Blocker]


class ApproveIn(BaseModel):
    expected_revision: int
    accept_remaining: bool = True


class DecisionIn(BaseModel):
    expected_revision: int
    reason: str | None = Field(default=None, max_length=500)


class DocumentPatchIn(BaseModel):
    expected_revision: int
    title: str | None = Field(default=None, min_length=1, max_length=200)
    doc_type: Literal["invoice", "purchase_order", "policy", "unknown"] | None = None
    assignee_id: uuid.UUID | None = None
    clear_assignee: bool = False
    priority: int | None = Field(default=None, ge=1, le=3)


class ReprocessIn(BaseModel):
    template_version_id: uuid.UUID | None = None


class HistoryEntry(Out):
    at: datetime
    kind: Literal["edit", "audit"]
    action: str
    actor: UserRef | None
    field_key: str | None = None
    old_value: Any = None
    new_value: Any = None
    reason: str | None = None
    data: dict[str, Any] = {}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class CommentOut(Out):
    id: uuid.UUID
    body: str
    author: UserRef | None
    created_at: datetime


class SignedUrlOut(Out):
    url: str
    expires_at: datetime


class SearchHit(Out):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_type: str
    status: str
    document_date: str | None
    page: int
    start: int
    end: int
    score: float
    signals: dict[str, Any]
    snippet: list[dict[str, Any]]
    flags: list[str]


class SearchOut(Out):
    query: str
    mode: str
    results: list[SearchHit]
    total_candidates: int
    embedding: str
    took_ms: int


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    doc_types: list[str] = []
    document_id: uuid.UUID | None = None


class CitationOut(Out):
    label: str
    document_id: uuid.UUID | None
    document_title: str | None
    page: int
    quote: str
    start: int | None
    end: int | None
    valid: bool
    invalid_reason: str | None


class AnswerOut(Out):
    id: uuid.UUID
    question: str
    status: Literal["answered", "insufficient_evidence"]
    text: str
    parts: list[dict[str, Any]]
    citations: list[CitationOut]
    latency_ms: int | None
    retrieval: dict[str, Any]
    created_at: datetime


class ExportPreviewIn(BaseModel):
    document_ids: list[uuid.UUID] = []


class ExportIn(BaseModel):
    format: Literal["csv", "json"]
    document_ids: list[uuid.UUID] = []


class ExportOut(Out):
    id: uuid.UUID
    format: str
    status: str
    row_count: int | None
    document_count: int
    checksum_sha256: str | None
    created_at: datetime
    requested_by: UserRef | None
    created: bool = False


class TemplateVersionOut(Out):
    id: uuid.UUID
    version_no: int
    schema_def: dict[str, Any]
    notes: str | None
    created_at: datetime
    created_by: UserRef | None
    is_current: bool


class TemplateOut(Out):
    id: uuid.UUID
    doc_type: str
    name: str
    current_version_no: int | None
    versions: list[TemplateVersionOut]
    example_output: dict[str, Any]
    documents_on_older_versions: int


class TemplatePublishIn(BaseModel):
    schema_def: dict[str, Any]
    notes: str | None = Field(default=None, max_length=500)


class EvalRunOut(Out):
    id: uuid.UUID
    status: str
    config: dict[str, Any]
    metrics: dict[str, Any]
    triggered_by: str
    error: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None


class EvalItemOut(Out):
    id: uuid.UUID
    item_key: str
    category: str
    kind: str
    field_key: str | None
    expected: Any
    actual: Any
    outcome: str
    failure_category: str | None
    details: dict[str, Any]


class SettingsPatchIn(BaseModel):
    date_order: Literal["DMY", "MDY"] | None = None
    retention_days: int | None = Field(default=None, ge=7, le=3650)
    low_confidence_threshold: float | None = Field(default=None, ge=0.1, le=0.95)


class MemberOut(Out):
    user_id: uuid.UUID
    display_name: str
    email: str
    role: str
    joined_at: datetime


class MemberPatchIn(BaseModel):
    role: Literal["viewer", "reviewer", "admin"]


class IntegrationIn(BaseModel):
    enabled: bool
    url: str = Field(max_length=300)
