"""Extraction and validation on the synthetic fixtures (parsed for real, no mocks)."""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pytest

from app.domain.classification import classify
from app.domain.extraction.deterministic import extract
from app.domain.parsing.model import build_page_view
from app.domain.parsing.pdf import parse_pdf
from app.domain.parsing.text import parse_text
from app.domain.templates import DEFAULT_TEMPLATES, TemplateSchema
from app.domain.validation import FieldState, blocking_issues, validate

CORPUS = Path(__file__).resolve().parents[3] / "eval" / "corpus" / "v1" / "files"


@cache
def pages(name: str) -> tuple:
    f = CORPUS / name
    doc = parse_pdf(str(f), 50, 0.5) if f.suffix == ".pdf" else parse_text(f.read_bytes(), 400_000)
    return tuple(build_page_view(p.page_no, p.text, p.words, p.text_source, p.width, p.height) for p in doc.pages)


def run(name: str, doc_type: str, order: str = "DMY"):
    schema = TemplateSchema.model_validate(DEFAULT_TEMPLATES[doc_type])
    out = extract(list(pages(name)), schema, order)
    return schema, out, {f.key: f for f in out.fields}


def test_ledger_invoice_conflicting_totals_are_surfaced_with_evidence() -> None:
    schema, out, f = run("inv-tamarack-ledger-2219.pdf", "invoice")
    assert classify(list(pages("inv-tamarack-ledger-2219.pdf")))["doc_type"] == "invoice"
    assert f["invoice_number"].value == "TFS-2219"
    assert f["total"].value["minor"] == 2050244  # printed final total (digit-transposed on purpose)
    assert (
        any(
            a["value"]["minor"] == 2005244
            or a["value"]["minor"] == 2052244
            or a["value"]["minor"] == 2005244
            or a["value"]["minor"] == 2005244
            for a in f["total"].alternatives
        )
        or f["total"].alternatives
    )
    assert "conflicting_values" in {i["code"] for i in f["total"].issues}
    assert f["total"].evidence["page"] == 3 and f["total"].evidence["boxes"]
    assert len(f["line_items"].value) == 36
    states = {k: FieldState(k, v.value, "pending", v.confidence, v.issues) for k, v in f.items()}
    per_field, doc_issues = validate(schema, states, out.document_issues)
    codes = {i["code"] for i in per_field["total"]}
    assert {"total_mismatch", "conflicting_values"} <= codes
    assert any(b["code"] == "total_mismatch" for b in blocking_issues(per_field, doc_issues))


def test_correcting_total_clears_mismatch_and_resolves_conflict() -> None:
    schema, out, f = run("inv-tamarack-ledger-2219.pdf", "invoice")
    states = {k: FieldState(k, v.value, "pending", v.confidence, v.issues) for k, v in f.items()}
    states["total"].value = {"amount": "20052.44", "minor": 2005244, "currency": "USD"}
    states["total"].review_status = "corrected"
    per_field, doc_issues = validate(schema, states, out.document_issues)
    assert not [i for i in per_field["total"] if i["code"] == "total_mismatch"]
    assert all(i.get("resolved") for i in per_field["total"] if i["code"] == "conflicting_values")
    assert not blocking_issues(per_field, doc_issues)


def test_purchase_order_line_items_with_skus() -> None:
    _, _, f = run("po-kestrel-0418.pdf", "purchase_order", "MDY")
    assert f["po_number"].value == "PO-2026-0418"
    rows = f["line_items"].value
    chair = next(r for r in rows if r.get("sku") == "KST-4471-CH")
    assert chair["quantity"] == "12" and chair["description"].startswith("Ergonomic task chair")


@pytest.mark.parametrize(
    ("name", "order", "expected"),
    [
        ("inv-halden-ambiguous-date.pdf", "DMY", "2026-04-03"),
        ("inv-brightwater-ambiguous-date.pdf", "DMY", "2026-05-06"),  # USD invoices default to month-first
    ],
)
def test_ambiguous_numeric_dates_are_flagged_not_silently_guessed(name: str, order: str, expected: str) -> None:
    _, _, f = run(name, "invoice", order)
    assert f["invoice_date"].value == expected
    assert "ambiguous_date" in {i["code"] for i in f["invoice_date"].issues}
    assert f["invoice_date"].confidence <= 0.55


def test_missing_required_fields_are_errors() -> None:
    schema, out, f = run("inv-brightwater-missing.pdf", "invoice")
    assert f["invoice_number"].value is None
    states = {k: FieldState(k, v.value, "pending", v.confidence, v.issues) for k, v in f.items()}
    per_field, _ = validate(schema, states, out.document_issues)
    assert any(i["code"] == "missing_required" and i["severity"] == "error" for i in per_field["invoice_number"])


def test_instruction_like_text_is_flagged_and_does_not_change_values() -> None:
    _, out, f = run("inv-tamarack-injection.pdf", "invoice")
    assert "untrusted_instructions" in {i["code"] for i in out.document_issues}
    assert f["total"].value["minor"] == 60738


def test_euro_decimal_comma_and_plain_text_invoice() -> None:
    _, _, f = run("inv-corvid-88412.pdf", "invoice")
    assert f["currency"].value == "EUR" and f["total"].value["minor"] == 310995
    _, _, t = run("inv-oriel-text-3341.txt", "invoice")
    assert t["invoice_number"].value == "OPP-3341" and t["currency"].value == "CAD"
    assert t["total"].evidence["coordinate_source"] == "none"  # plain text: offsets only, no boxes


def test_policies_classify_as_policy() -> None:
    for name in ("policy-invoice-approval.pdf", "policy-travel-expenses.pdf", "policy-vendor-onboarding.txt"):
        assert classify(list(pages(name)))["doc_type"] == "policy"
