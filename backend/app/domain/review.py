"""Human review: corrections, acceptance, rejection and document approval.

Rules
* The raw extraction (`raw_value`, `raw_text`, `evidence`) is never modified (a database trigger enforces it).
* Every change writes a ReviewEdit (field history) and an AuditEvent (who/when/what).
* Optimistic concurrency: callers send the revision they saw; a mismatch returns 409 with the current state.
* Approval is refused while any unresolved error remains or a required field has not been accepted/corrected.
  There is no override for errors.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Unprocessable
from app.db.models import Document, ExtractedField, ReviewEdit, User
from app.domain import audit
from app.domain.money import CURRENCY_EXPONENT, is_exact, money_value
from app.domain.pipeline.stages import refresh_document_state, revalidate
from app.domain.template_store import resolve
from app.domain.validation import check_value_shape

LOCKED = ("approved", "rejected")


def _now() -> datetime:
    return datetime.now(UTC)


def _check_doc_revision(doc: Document, expected: int | None) -> None:
    if expected is not None and expected != doc.revision:
        raise Conflict(
            "The document changed since you loaded it. Reload to see the latest values.",
            code="stale_revision",
            details={"current_revision": doc.revision},
        )


def _lock_field(db: Session, doc: Document, field_id: Any, expected_revision: int) -> ExtractedField:
    f = db.get(ExtractedField, field_id, with_for_update=True)
    if f is None or f.document_id != doc.id or f.run_id != doc.active_run_id:
        raise Unprocessable("That field is not part of the current extraction.")
    if doc.status in LOCKED:
        raise Conflict(f"The document is {doc.status}. Reopen it before changing fields.", code="document_locked")
    if f.revision != expected_revision:
        raise Conflict(
            "Someone else changed this field. Review their change before saving yours.",
            code="stale_revision",
            details={
                "current_revision": f.revision,
                "current_value": f.current_value,
                "review_status": f.review_status,
            },
        )
    return f


def normalise_input(value_type: str, value: Any, doc_currency: str | None, columns: list[str] | None = None) -> Any:
    """Turn reviewer input into the canonical stored shape, refusing anything inexact."""
    if value is None or value == "":
        return None
    if value_type == "money":
        if isinstance(value, dict):
            amount, currency = value.get("amount"), (value.get("currency") or doc_currency)
        else:
            amount, currency = value, doc_currency
        if not currency or currency not in CURRENCY_EXPONENT:
            raise Unprocessable("A supported currency is required for amounts.")
        try:
            dec = Decimal(str(amount).replace(",", "").strip())
        except InvalidOperation as exc:
            raise Unprocessable(f"'{amount}' is not a number.") from exc
        if not dec.is_finite():
            raise Unprocessable("Amounts must be finite numbers.")
        if not is_exact(dec, currency):
            raise Unprocessable(f"{currency} amounts have at most {CURRENCY_EXPONENT[currency]} decimal places.")
        return money_value(dec, currency)
    if value_type == "date":
        try:
            return date.fromisoformat(str(value)).isoformat()
        except ValueError as exc:
            raise Unprocessable("Dates must be in YYYY-MM-DD format.") from exc
    if value_type == "currency":
        code = str(value).strip().upper()
        if code not in CURRENCY_EXPONENT:
            raise Unprocessable(f"'{value}' is not a supported ISO 4217 currency code.")
        return code
    if value_type == "decimal":
        try:
            return str(Decimal(str(value)))
        except InvalidOperation as exc:
            raise Unprocessable(f"'{value}' is not a number.") from exc
    if value_type == "table":
        if not isinstance(value, list) or len(value) > 500:
            raise Unprocessable("Line items must be a list of at most 500 rows.")
        rows = []
        for i, row in enumerate(value):
            if not isinstance(row, dict):
                raise Unprocessable(f"Row {i + 1} must be an object.")
            clean: dict[str, Any] = {}
            for k in columns or []:
                if k not in row or row[k] in (None, ""):
                    continue
                v = row[k]
                if k in ("unit_price", "amount"):
                    clean[k] = normalise_input("money", v, doc_currency)
                elif k == "quantity":
                    clean[k] = normalise_input("decimal", v, doc_currency)
                else:
                    clean[k] = re.sub(r"\s+", " ", str(v)).strip()[:500]
            rows.append(clean)
        return rows
    text = re.sub(r"\s+", " ", str(value)).strip()
    if len(text) > 500:
        raise Unprocessable("Values are limited to 500 characters.")
    return text


def _after_change(db: Session, doc: Document) -> None:
    doc.revision += 1
    refresh_document_state(db, doc, revalidate(db, doc))


def correct_field(
    db: Session, doc: Document, field_id: Any, actor: User, value: Any, reason: str, expected_revision: int
) -> ExtractedField:
    f = _lock_field(db, doc, field_id, expected_revision)
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise Unprocessable("Give a short reason for the correction (at least 3 characters).")
    _, schema = resolve(db, doc.workspace_id, doc.doc_type)
    fdef = next((x for x in schema.fields if x.key == f.field_key), None) if schema else None
    currency_field = db.scalar(
        select(ExtractedField).where(ExtractedField.run_id == f.run_id, ExtractedField.field_key == "currency")
    )
    currency = (
        currency_field.current_value if currency_field and isinstance(currency_field.current_value, str) else None
    )
    columns = [c.key for c in fdef.columns] if fdef and fdef.columns else None
    new_value = normalise_input(f.value_type, value, currency, columns)
    shape = [i for i in check_value_shape(f.value_type, new_value) if i["severity"] == "error"]
    if shape:
        raise Unprocessable(shape[0]["message"])
    old = f.current_value
    f.current_value = new_value
    f.review_status = "corrected"
    f.revision += 1
    f.reviewed_by = actor.id
    f.reviewed_at = _now()
    db.add(
        ReviewEdit(
            workspace_id=doc.workspace_id,
            document_id=doc.id,
            field_id=f.id,
            field_key=f.field_key,
            actor_id=actor.id,
            action="correct",
            old_value=old,
            new_value=new_value,
            reason=reason[:500],
        )
    )
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=actor.id,
        action="field.corrected",
        entity_type="document",
        entity_id=doc.id,
        data={"field": f.field_key, "old": old, "new": new_value, "reason": reason[:500]},
    )
    _after_change(db, doc)
    return f


def set_field_status(
    db: Session, doc: Document, field_id: Any, actor: User, status: str, reason: str | None, expected_revision: int
) -> ExtractedField:
    if status not in ("accepted", "rejected", "pending"):
        raise Unprocessable("Unknown review action.")
    f = _lock_field(db, doc, field_id, expected_revision)
    reason = (reason or "").strip()
    if status == "rejected" and len(reason) < 3:
        raise Unprocessable("Give a short reason for rejecting this value.")
    old_status, old_value = f.review_status, f.current_value
    action = {"accepted": "accept", "rejected": "reject", "pending": "reset"}[status]
    if status == "pending":
        f.current_value = f.raw_value  # reset to the original extraction
    f.review_status = status
    f.revision += 1
    f.reviewed_by = actor.id if status != "pending" else None
    f.reviewed_at = _now() if status != "pending" else None
    db.add(
        ReviewEdit(
            workspace_id=doc.workspace_id,
            document_id=doc.id,
            field_id=f.id,
            field_key=f.field_key,
            actor_id=actor.id,
            action=action,
            old_value=old_value,
            new_value=f.current_value,
            reason=reason[:500] or None,
        )
    )
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=actor.id,
        action=f"field.{action}",
        entity_type="document",
        entity_id=doc.id,
        data={"field": f.field_key, "from_status": old_status, "reason": reason[:500] or None},
    )
    _after_change(db, doc)
    return f


def approval_blockers(db: Session, doc: Document) -> list[dict[str, Any]]:
    summary = revalidate(db, doc)
    blockers = [{"code": b["code"], "field": b.get("field"), "message": b["message"]} for b in summary["blocking"]]
    fields = db.scalars(select(ExtractedField).where(ExtractedField.run_id == doc.active_run_id)).all()
    for f in fields:
        if f.required and f.review_status not in ("accepted", "corrected"):
            blockers.append(
                {
                    "code": "not_reviewed",
                    "field": f.field_key,
                    "message": f"{f.label} is required and has not been accepted or corrected.",
                }
            )
    return blockers


def approve(db: Session, doc: Document, actor: User, expected_revision: int, accept_remaining: bool) -> dict[str, Any]:
    _check_doc_revision(doc, expected_revision)
    if doc.doc_type not in ("invoice", "purchase_order") or doc.active_run_id is None:
        raise Unprocessable("Only invoices and purchase orders with extracted fields can be approved.")
    if doc.status in LOCKED:
        raise Conflict(f"The document is already {doc.status}.")
    accepted: list[str] = []
    if accept_remaining:
        summary = revalidate(db, doc)
        erroring = {
            k
            for k, issues in summary["per_field"].items()
            for i in issues
            if i["severity"] == "error" and not i.get("resolved")
        }
        for f in db.scalars(
            select(ExtractedField).where(
                ExtractedField.run_id == doc.active_run_id, ExtractedField.review_status == "pending"
            )
        ):
            if f.field_key in erroring or (f.required and f.current_value in (None, "", [])):
                continue
            f.review_status = "accepted"
            f.revision += 1
            f.reviewed_by = actor.id
            f.reviewed_at = _now()
            accepted.append(f.field_key)
            db.add(
                ReviewEdit(
                    workspace_id=doc.workspace_id,
                    document_id=doc.id,
                    field_id=f.id,
                    field_key=f.field_key,
                    actor_id=actor.id,
                    action="accept",
                    old_value=f.current_value,
                    new_value=f.current_value,
                    reason="Accepted as extracted when approving",
                )
            )
        db.flush()
    blockers = approval_blockers(db, doc)
    if blockers:
        db.rollback()
        raise Conflict("The document cannot be approved yet.", code="approval_blocked", details={"blockers": blockers})
    doc.status = "approved"
    doc.approved_by = actor.id
    doc.approved_at = _now()
    doc.revision += 1
    snapshot = approved_snapshot(db, doc)
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=actor.id,
        action="document.approved",
        entity_type="document",
        entity_id=doc.id,
        data={"accepted_on_approval": accepted, "values_sha256": digest},
    )
    return {"accepted_on_approval": accepted, "values_sha256": digest}


def reject_document(db: Session, doc: Document, actor: User, reason: str, expected_revision: int) -> None:
    _check_doc_revision(doc, expected_revision)
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise Unprocessable("Give a short reason for rejecting the document.")
    if doc.status in LOCKED:
        raise Conflict(f"The document is already {doc.status}.")
    doc.status = "rejected"
    doc.revision += 1
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=actor.id,
        action="document.rejected",
        entity_type="document",
        entity_id=doc.id,
        data={"reason": reason[:500]},
    )


def reopen(db: Session, doc: Document, actor: User, expected_revision: int, reason: str | None) -> None:
    _check_doc_revision(doc, expected_revision)
    if doc.status not in LOCKED:
        raise Conflict("Only approved or rejected documents can be reopened.")
    previous = doc.status
    doc.status = "needs_review"
    doc.approved_by = None
    doc.approved_at = None
    refresh_document_state(db, doc)
    doc.revision += 1
    audit.record(
        db,
        workspace_id=doc.workspace_id,
        actor_id=actor.id,
        action="document.reopened",
        entity_type="document",
        entity_id=doc.id,
        data={"from": previous, "reason": (reason or "")[:500]},
    )


def approved_snapshot(db: Session, doc: Document) -> dict[str, Any]:
    fields = db.scalars(
        select(ExtractedField).where(ExtractedField.run_id == doc.active_run_id).order_by(ExtractedField.position)
    ).all()
    return {f.field_key: (f.current_value if f.review_status != "rejected" else None) for f in fields}
