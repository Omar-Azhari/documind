"""Optional approval webhook to a *local accounting sandbox*. Nothing is ever posted to a real accounting system.

* The target host must be on WEBHOOK_ALLOWED_HOSTS (default: 127.0.0.1, localhost); redirects are not followed.
* Each delivery is signed: X-DocuMind-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>.
* Delivery runs as a job in the durable ledger (kind "webhook") with retries and backoff; an Idempotency-Key
  header lets the receiver drop duplicates.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Unprocessable
from app.db.models import Document, IngestionJob, Integration, WebhookDelivery, Workspace
from app.domain.exports import build
from app.domain.pipeline.jobs import _after_commit_notify, _insert_job

KIND = "accounting_sandbox"


def validate_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise Unprocessable("Enter an http(s) URL.")
    if parsed.hostname not in get_settings().webhook_allowed_hosts:
        raise Unprocessable(
            f"Only these hosts are allowed: {', '.join(get_settings().webhook_allowed_hosts)}. "
            "DocuMind only posts to a local accounting sandbox.",
            code="host_not_allowed",
        )
    if parsed.username or parsed.password:
        raise Unprocessable("Credentials in the URL are not allowed.")
    return url.strip()


def sign(secret: str, body: bytes, ts: int | None = None) -> str:
    ts = ts or int(time.time())
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def verify(secret: str, header: str, body: bytes, tolerance: int = 300) -> bool:
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    return hmac.compare_digest(sign(secret, body, ts), header)


def queue_approval_webhook(db: Session, ws: Workspace, doc: Document) -> WebhookDelivery | None:
    integ = db.scalar(
        select(Integration).where(
            Integration.workspace_id == ws.id, Integration.kind == KIND, Integration.enabled.is_(True)
        )
    )
    if integ is None:
        return None
    key = f"approved:{doc.id}:{doc.revision}"
    delivery = WebhookDelivery(
        integration_id=integ.id,
        workspace_id=ws.id,
        event="document.approved",
        idempotency_key=key,
        status="queued",
        attempts=0,
    )
    db.add(delivery)
    db.flush()
    _insert_job(
        db,
        {
            "workspace_id": ws.id,
            "document_id": doc.id,
            "kind": "webhook",
            "stages": ["deliver"],
            "max_attempts": 4,
            "priority": 2,
            "idempotency_key": f"webhook:{delivery.id}",
            "options": {"delivery_id": str(delivery.id)},
        },
    )
    _after_commit_notify(db)
    return delivery


def payload_for(db: Session, ws: Workspace, doc: Document, key: str) -> bytes:
    _, _, docs = build(db, [doc], "json")
    body = {
        "event": "document.approved",
        "workspace": ws.slug,
        "idempotency_key": key,
        "sandbox": True,
        "document": docs[0] if docs else None,
    }
    return json.dumps(body, separators=(",", ":"), default=str).encode()


def deliver(db: Session, job: IngestionJob) -> dict[str, Any]:
    from app.domain.pipeline.stages import StageError

    delivery = db.get(WebhookDelivery, uuid.UUID(job.options["delivery_id"]))
    if delivery is None:
        return {"skipped": "delivery removed"}
    integ = db.get(Integration, delivery.integration_id)
    doc = db.get(Document, job.document_id) if job.document_id else None
    ws = db.get(Workspace, delivery.workspace_id)
    if integ is None or not integ.enabled or doc is None or ws is None:
        delivery.status = "cancelled"
        return {"skipped": "integration disabled or document deleted"}
    url = validate_url(integ.config.get("url", ""))
    body = payload_for(db, ws, doc, delivery.idempotency_key)
    delivery.attempts += 1
    try:
        resp = httpx.post(
            url,
            content=body,
            timeout=5.0,
            follow_redirects=False,
            headers={
                "Content-Type": "application/json",
                "X-DocuMind-Signature": sign(integ.secret or "", body),
                "X-DocuMind-Workspace": ws.slug,
                "Idempotency-Key": delivery.idempotency_key,
                "User-Agent": "DocuMind-Webhook/1",
            },
        )
    except httpx.HTTPError as exc:
        delivery.status, delivery.error = "retrying", f"{type(exc).__name__}"
        db.commit()
        raise StageError("webhook_unreachable", f"Sandbox not reachable: {type(exc).__name__}", True) from exc
    delivery.response_code = resp.status_code
    if resp.status_code >= 500:
        delivery.status, delivery.error = "retrying", f"HTTP {resp.status_code}"
        db.commit()
        raise StageError("webhook_http_error", f"Sandbox answered HTTP {resp.status_code}", True)
    delivery.status = "delivered" if resp.status_code < 300 else "rejected"
    delivery.error = None if resp.status_code < 300 else f"HTTP {resp.status_code}"
    return {"status": delivery.status, "http": resp.status_code}
