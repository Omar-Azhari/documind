"""Health/readiness, signed file downloads and the local accounting sandbox receiver."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.adapters.queue import get_notifier
from app.adapters.storage import get_storage
from app.api.deps import Principal, current_principal
from app.core.config import get_settings
from app.core.errors import Forbidden, NotFound
from app.core.security import verify_signed_payload
from app.db.models import Integration, Membership, SandboxReceipt, WorkerHeartbeat, Workspace
from app.db.session import get_db
from app.domain.webhooks import KIND, verify

router = APIRouter(tags=["system"])


@router.get("/api/healthz", summary="Liveness")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/readyz", summary="Readiness: database, storage, queue doorbell and workers")
def readyz(db: Session = Depends(get_db)) -> JSONResponse:
    checks: dict[str, Any] = {}
    try:
        db.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
    checks["storage"] = "ok" if get_storage().health() else "error"
    checks["queue_doorbell"] = "ok" if get_notifier().health() else "degraded (polling)"
    try:
        cutoff = datetime.now(UTC) - timedelta(seconds=30)
        live = db.scalars(
            select(WorkerHeartbeat).where(WorkerHeartbeat.last_seen_at > cutoff, WorkerHeartbeat.status != "stopped")
        ).all()
        checks["workers"] = len(live)
    except Exception:
        checks["workers"] = "unknown"
    ready = checks["database"] == "ok" and checks["storage"] == "ok"
    return JSONResponse(
        {
            "status": "ready" if ready else "not_ready",
            "checks": checks,
            "mode": "demo" if get_settings().demo_mode else "standard",
        },
        status_code=200 if ready else 503,
    )


@router.get("/api/files/{token}", summary="Download a file through a short-lived signed link", response_class=Response)
def signed_file(
    token: str, principal: Principal = Depends(current_principal), db: Session = Depends(get_db)
) -> Response:
    body = verify_signed_payload(get_settings().secret_key, token)
    if body is None:
        raise NotFound("This link has expired or is not valid.", code="link_expired")
    if body.get("u") != str(principal.user.id):
        raise Forbidden("This link was issued to another user.")
    member = db.scalar(
        select(Membership).where(Membership.user_id == principal.user.id, Membership.workspace_id == body.get("w"))
    )
    if member is None:
        raise NotFound("This link has expired or is not valid.", code="link_expired")
    data = get_storage().get(body["k"])
    name = "".join(ch for ch in str(body.get("fn", "download")) if ch.isalnum() or ch in "._- ")[:120] or "download"
    return Response(
        content=data,
        media_type=body.get("ct", "application/octet-stream"),
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )


@router.post(
    "/api/sandbox/accounting/receive",
    summary="Local accounting sandbox: verifies and stores webhooks",
    tags=["integrations"],
)
async def sandbox_receive(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > 512_000:
        return {"accepted": False, "reason": "payload too large"}
    slug = request.headers.get("x-documind-workspace", "")
    signature = request.headers.get("x-documind-signature", "")
    ws = db.scalar(select(Workspace).where(Workspace.slug == slug))
    integ = (
        db.scalar(select(Integration).where(Integration.workspace_id == ws.id, Integration.kind == KIND))
        if ws
        else None
    )
    valid = bool(integ and integ.secret and verify(integ.secret, signature, raw))
    try:
        body = json.loads(raw) if valid else {}
    except json.JSONDecodeError:
        body, valid = {}, False
    key = request.headers.get("idempotency-key", "")
    duplicate = False
    if valid and key:
        duplicate = (
            db.scalar(
                select(SandboxReceipt.id).where(
                    SandboxReceipt.workspace_slug == slug, SandboxReceipt.body["idempotency_key"].astext == key
                )
            )
            is not None
        )
    db.add(
        SandboxReceipt(
            workspace_slug=slug or None,
            event=str(body.get("event", "unknown"))[:60],
            signature_valid=valid,
            body=body if valid else {},
            note="Duplicate delivery ignored."
            if duplicate
            else (
                "Sandbox only: recorded, not posted to any accounting system."
                if valid
                else "Rejected: signature missing or invalid."
            ),
        )
    )
    db.commit()
    if not valid:
        return JSONResponse({"accepted": False, "reason": "invalid signature"}, status_code=401)  # type: ignore[return-value]
    return {"accepted": True, "duplicate": duplicate, "sandbox": True}
