"""Generate the synthetic fixtures and the versioned evaluation corpus.

    python -m app.fixtures.generate            # writes fixtures/ and eval/corpus/v1/ at the repo root

Outputs are deterministic: running it twice produces byte-identical files (checked by the manifest hashes).
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.config import REPO_ROOT
from app.fixtures import render
from app.fixtures.specs import InvoiceSpec, PurchaseOrderSpec, invoice_specs, po_specs, policy_specs

CORPUS_VERSION = "v1"
CORPUS_DIR = REPO_ROOT / "eval" / "corpus" / CORPUS_VERSION
FIXTURE_DIR = REPO_ROOT / "fixtures"


def _money(v: Decimal, currency: str) -> dict[str, Any]:
    from app.domain.money import money_value

    return money_value(v, currency)


def invoice_truth(spec: InvoiceSpec) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "supplier_name": spec.supplier,
        "invoice_number": spec.invoice_number,
        "invoice_date": spec.invoice_date.isoformat(),
        "due_date": spec.due_date.isoformat() if spec.due_date else None,
        "po_reference": spec.po_reference,
        "currency": spec.currency,
        "subtotal": _money(spec.subtotal, spec.currency),
        "tax": _money(spec.tax, spec.currency),
        "total": _money(spec.total, spec.currency),
        "payment_terms": spec.payment_terms if spec.layout != "text" or spec.payment_terms else None,
    }
    items = [
        {
            "description": i.description,
            "quantity": str(i.quantity),
            "unit_price": _money(i.unit_price, spec.currency),
            "amount": _money(i.amount, spec.currency),
        }
        for i in spec.items
    ]
    return {"doc_type": "invoice", "fields": fields, "line_items": items}


def po_truth(spec: PurchaseOrderSpec) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "po_number": spec.po_number,
        "buyer_name": spec.buyer,
        "vendor_name": spec.vendor,
        "order_date": spec.order_date.isoformat(),
        "delivery_date": spec.delivery_date.isoformat() if spec.delivery_date else None,
        "currency": spec.currency,
        "subtotal": _money(spec.subtotal, spec.currency),
        "total": _money(spec.total, spec.currency),
    }
    items = [
        {
            "sku": i.sku,
            "description": i.description,
            "quantity": str(i.quantity),
            "unit_price": _money(i.unit_price, spec.currency),
            "amount": _money(i.amount, spec.currency),
        }
        for i in spec.items
    ]
    return {"doc_type": "purchase_order", "fields": fields, "line_items": items}


# Known passages for retrieval recall@k and question answering. `page` is 1-based; `contains` must appear verbatim
# in the retrieved chunk for it to count as a hit.
RETRIEVAL_QUERIES: list[dict[str, Any]] = [
    {
        "id": "q01",
        "query": "approval required for invoices above 10,000",
        "item": "policy-invoice-approval",
        "page": 1,
        "contains": "two budget holders",
    },
    {
        "id": "q02",
        "query": "CFO sign-off threshold",
        "item": "policy-invoice-approval",
        "page": 1,
        "contains": "Chief Financial Officer",
    },
    {
        "id": "q03",
        "query": "what happens when the invoice total does not match the line items",
        "item": "policy-invoice-approval",
        "page": 2,
        "contains": "corrected invoice or credit note",
    },
    {
        "id": "q04",
        "query": "payment run days",
        "item": "policy-invoice-approval",
        "page": 2,
        "contains": "every Tuesday and Thursday",
    },
    {
        "id": "q05",
        "query": "hotel nightly limit London",
        "item": "policy-travel-expenses",
        "page": 1,
        "contains": "160.00 GBP in London",
    },
    {
        "id": "q06",
        "query": "deadline for submitting expense receipts",
        "item": "policy-travel-expenses",
        "page": 2,
        "contains": "within 30 days",
    },
    {
        "id": "q07",
        "query": "verify vendor bank detail change",
        "item": "policy-vendor-onboarding",
        "page": 1,
        "contains": "phone number already on file",
    },
    {"id": "q08", "query": "KST-4471-CH", "item": "po-kestrel-0418", "page": 1, "contains": "KST-4471-CH"},
    {
        "id": "q09",
        "query": "ergonomic task chair mesh back purchase order",
        "item": "po-kestrel-0418",
        "page": 1,
        "contains": "Ergonomic task chair",
    },
    {
        "id": "q10",
        "query": "monitor arm dual gas spring",
        "item": "po-kestrel-0418",
        "page": 1,
        "contains": "Monitor arm",
    },
    {
        "id": "q11",
        "query": "benchtop pH meter",
        "item": "inv-brightwater-5521",
        "page": 1,
        "contains": "Benchtop pH meter",
    },
    {
        "id": "q12",
        "query": "late payment interest Bank of England",
        "item": "inv-halden-0142",
        "page": 1,
        "contains": "Bank of England",
    },
    {
        "id": "q13",
        "query": "pest control inspection quarterly",
        "item": "inv-tamarack-ledger-2219",
        "page": 1,
        "contains": "Pest control inspection",
    },
    {
        "id": "q14",
        "query": "container drayage Hamburg Bremen",
        "item": "inv-corvid-88412",
        "page": 1,
        "contains": "Container drayage",
    },
    {
        "id": "q15",
        "query": "public liability insurance cover for new vendors",
        "item": "policy-vendor-onboarding",
        "page": 1,
        "contains": "public liability",
    },
]

QA_QUERIES: list[dict[str, Any]] = [
    {
        "id": "a01",
        "question": "How many ergonomic task chairs were ordered on PO-2026-0418?",
        "answerable": True,
        "expect_in_answer": "12",
        "item": "po-kestrel-0418",
        "page": 1,
    },
    {
        "id": "a02",
        "question": "Who must approve invoices above 50,000?",
        "answerable": True,
        "expect_in_answer": "Chief Financial Officer",
        "item": "policy-invoice-approval",
        "page": 1,
    },
    {
        "id": "a03",
        "question": "What is the hotel limit in London?",
        "answerable": True,
        "expect_in_answer": "160.00",
        "item": "policy-travel-expenses",
        "page": 1,
    },
    {
        "id": "a04",
        "question": "When are payment runs?",
        "answerable": True,
        "expect_in_answer": "Tuesday",
        "item": "policy-invoice-approval",
        "page": 2,
    },
    {
        "id": "a05",
        "question": "How are vendor bank detail changes verified?",
        "answerable": True,
        "expect_in_answer": "phone number already on file",
        "item": "policy-vendor-onboarding",
        "page": 1,
    },
    {"id": "a06", "question": "What is the parental leave entitlement?", "answerable": False},
    {"id": "a07", "question": "Which supplier won the 2025 sustainability award?", "answerable": False},
    {"id": "a08", "question": "What is the company's share price target?", "answerable": False},
]


def build_corpus(write: bool = True) -> dict[str, Any]:
    files_dir = CORPUS_DIR / "files"
    items: list[dict[str, Any]] = []

    def emit(key: str, data: bytes, ext: str, category: str, truth: dict[str, Any] | None, flags: list[str]) -> None:
        name = f"{key}.{ext}"
        if write:
            files_dir.mkdir(parents=True, exist_ok=True)
            (files_dir / name).write_bytes(data)
        items.append(
            {
                "key": key,
                "file": f"files/{name}",
                "sha256": hashlib.sha256(data).hexdigest(),
                "category": category,
                "expected": truth,
                "expected_flags": flags,
                "requires_ocr": category == "noisy_scan",
            }
        )

    for inv in invoice_specs():
        data, ext = render.render_invoice(inv)
        emit(inv.key, data, ext, inv.category, invoice_truth(inv), inv.expected_flags)
    for po in po_specs():
        emit(po.key, render.render_po(po), "pdf", po.category, po_truth(po), po.expected_flags)
    for pol in policy_specs():
        data, ext = render.render_policy(pol)
        emit(pol.key, data, ext, "policy", {"doc_type": "policy", "fields": {}, "line_items": []}, [])

    manifest: dict[str, Any] = {
        "name": "documind-synthetic",
        "version": CORPUS_VERSION,
        "description": "Synthetic invoices, purchase orders and policies generated by app.fixtures.generate. "
        "All entities are fictional. Ground truth comes from the same specs that render the files.",
        "normalisation": {
            "string": "Unicode NFKC, casefold, collapse whitespace, strip surrounding punctuation",
            "identifier": "as string, plus remove spaces",
            "date": "ISO 8601 exact match",
            "money": "exact match on minor units and ISO currency",
            "quantity": "numeric equality (Decimal)",
            "line_items": "row matched on normalised description; row correct when quantity and amount match",
        },
        "items": items,
        "retrieval_queries": RETRIEVAL_QUERIES,
        "qa_queries": QA_QUERIES,
    }
    digest = hashlib.sha256(json.dumps([i["sha256"] for i in items]).encode()).hexdigest()
    manifest["checksum"] = digest
    if write:
        (CORPUS_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def build_demo_fixtures() -> list[Path]:
    """Files for the golden path walkthrough and for manual testing (also used by tests and seed)."""
    FIXTURE_DIR.mkdir(exist_ok=True)
    out: list[Path] = []
    inv = {s.key: s for s in invoice_specs()}
    po = {s.key: s for s in po_specs()}
    targets: list[tuple[str, bytes]] = [
        ("golden/invoice-tamarack-TFS-2219-3pages.pdf", render.render_invoice(inv["inv-tamarack-ledger-2219"])[0]),
        ("golden/purchase-order-PO-2026-0418.pdf", render.render_po(po["po-kestrel-0418"])),
        ("invalid/encrypted-statement.pdf", render.encrypted_pdf()),
        ("invalid/damaged-scan.pdf", render.damaged_pdf()),
        ("invalid/not-a-pdf.pdf", b"PK\x03\x04 this is a zip archive renamed to .pdf\n"),
        ("invalid/binary-notes.txt", b"\x00\x01\x02binary\x00"),
    ]
    for rel, data in targets:
        path = FIXTURE_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        out.append(path)
    return out


def main() -> None:
    manifest = build_corpus()
    paths = build_demo_fixtures()
    print(
        f"corpus {manifest['version']}: {len(manifest['items'])} documents, "
        f"{len(manifest['retrieval_queries'])} retrieval queries, {len(manifest['qa_queries'])} QA queries"
    )
    print(f"checksum {manifest['checksum']}")
    for p in paths:
        print(f"fixture {p.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
