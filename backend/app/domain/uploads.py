"""Upload validation, storage and tenant-scoped de-duplication.

Checks happen in this order and stop at the first failure, each with a stable error code:
    count/size limits -> extension allow-list -> magic bytes / content sniffing -> cheap structure checks
    (PDF header + EOF marker, encryption dictionary; UTF-8 text without NULs) -> duplicate check.
Full parsing happens later in an isolated worker process (see app/domain/parsing/isolation.py).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.adapters.storage import get_storage
from app.core.config import get_settings
from app.db.models import Document, DocumentVersion, User, Workspace
from app.domain import audit
from app.domain.pipeline.jobs import enqueue_ingest

ALLOWED = {".pdf": "application/pdf", ".txt": "text/plain"}


class UploadRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class UploadResult:
    filename: str
    status: str  # accepted | duplicate | rejected
    code: str | None = None
    message: str | None = None
    document_id: uuid.UUID | None = None
    version_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in self.__dict__.items()}


def safe_display_name(filename: str) -> str:
    """Display-only name: strip paths and control characters. Never used to build storage paths."""
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in unicodedata.normalize("NFKC", name) if unicodedata.category(ch)[0] != "C")
    name = re.sub(r"\s+", " ", name).strip() or "untitled"
    return name[:200]


def sniff(filename: str, data: bytes) -> str:
    settings = get_settings()
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED:
        raise UploadRejected(
            "unsupported_type", f"Only PDF and plain-text (.txt) files are accepted, not '{ext or 'no extension'}'."
        )
    if not data:
        raise UploadRejected("empty_file", "The file is empty.")
    if len(data) > settings.upload_max_bytes:
        raise UploadRejected(
            "too_large", f"The file is {len(data) / 1e6:.1f} MB; the limit is {settings.upload_max_bytes / 1e6:.0f} MB."
        )
    if ext == ".pdf":
        head = data[:1024]
        if b"%PDF-" not in head:
            raise UploadRejected("content_mismatch", "The file has a .pdf extension but is not a PDF.")
        if b"%%EOF" not in data[-2048:]:
            raise UploadRejected("pdf_truncated", "The PDF appears to be truncated (no end-of-file marker).")
        if re.search(rb"/Encrypt\s", data[-4096:]) or re.search(rb"/Encrypt\s+\d+\s+\d+\s+R", data):
            raise UploadRejected(
                "pdf_encrypted",
                "The PDF is password-protected or encrypted. Remove the protection and upload it again.",
            )
        return ALLOWED[ext]
    if b"\x00" in data[:65536]:
        raise UploadRejected("content_mismatch", "The file has a .txt extension but contains binary data.")
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UploadRejected("text_encoding", "Text files must be UTF-8 encoded.") from exc
    return ALLOWED[ext]


def _storage_key(workspace_id: uuid.UUID) -> tuple[str, str]:
    object_id = uuid.uuid4().hex  # random, unguessable, unrelated to the filename
    return f"ws/{workspace_id.hex}/doc/{object_id}", f"ws/{workspace_id.hex}/doc/{object_id}/original"


def ingest_upload(
    db: Session,
    *,
    workspace: Workspace,
    user: User,
    filename: str,
    data: bytes,
    duplicate_policy: str = "skip",
    target_document_id: uuid.UUID | None = None,
    options: dict[str, Any] | None = None,
) -> UploadResult:
    display = safe_display_name(filename)
    try:
        mime = sniff(display, data)
    except UploadRejected as exc:
        return UploadResult(display, "rejected", exc.code, exc.message)
    checksum = hashlib.sha256(data).hexdigest()

    # Serialise concurrent uploads of the same bytes into the same workspace.
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"{workspace.id}:{checksum}"})
    existing = db.execute(
        select(DocumentVersion, Document)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentVersion.workspace_id == workspace.id, DocumentVersion.checksum_sha256 == checksum)
        .order_by(DocumentVersion.created_at.desc())
    ).first()

    document: Document | None = None
    if target_document_id is not None:
        document = db.get(Document, target_document_id)
        if document is None or document.workspace_id != workspace.id:
            return UploadResult(display, "rejected", "not_found", "The document to add a version to was not found.")
    elif existing is not None:
        if duplicate_policy == "skip":
            _, doc = existing
            return UploadResult(
                display,
                "duplicate",
                "duplicate",
                f"Identical content was already uploaded as '{doc.title}'.",
                document_id=doc.id,
            )
        if duplicate_policy == "new_version":
            document = existing[1]

    if document is None:
        document = Document(workspace_id=workspace.id, title=display, created_by=user.id, status="queued")
        db.add(document)
        db.flush()
    version_no = (
        db.scalar(select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == document.id)) or 0
    ) + 1
    prefix, key = _storage_key(workspace.id)
    storage = get_storage()
    storage.put(key, data, mime)
    try:
        version = DocumentVersion(
            workspace_id=workspace.id,
            document_id=document.id,
            version_no=version_no,
            original_filename=display,
            mime=mime,
            size_bytes=len(data),
            checksum_sha256=checksum,
            storage_key=key,
            created_by=user.id,
        )
        db.add(version)
        db.flush()
        document.current_version_id = version.id
        document.status = "queued"
        document.revision += 1
        job = enqueue_ingest(db, document=document, version=version, user=user, options=options)
        audit.record(
            db,
            workspace_id=workspace.id,
            actor_id=user.id,
            action="document.uploaded",
            entity_type="document",
            entity_id=document.id,
            data={
                "version": version_no,
                "sha256": checksum,
                "size_bytes": len(data),
                "mime": mime,
                "duplicate_of": str(existing[1].id) if existing and duplicate_policy == "new_version" else None,
            },
        )
        db.flush()
    except Exception:
        storage.delete_prefix(prefix)  # compensate: no orphaned object if the DB write fails
        raise
    return UploadResult(display, "accepted", document_id=document.id, version_id=version.id, job_id=job.id)
