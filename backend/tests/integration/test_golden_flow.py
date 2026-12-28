"""The golden path, end to end through the HTTP API with a real database, storage and worker code path.

upload 3-page invoice (conflicting total) + PO -> pipeline -> flagged validation with evidence -> correct a field
-> approve -> export CSV -> audit trail; search a PO item; ask a question; click-through citation; abstention.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from tests.conftest import GOLDEN_INVOICE, GOLDEN_PO, run_worker, upload


def _fields(detail: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["key"]: f for f in detail["fields"]}


def test_golden_flow(app_client: Any, world: dict[str, Any]) -> None:
    rex = app_client("reviewer")
    r = upload(rex, "acme-ops", GOLDEN_INVOICE, GOLDEN_PO)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["accepted"] == 2
    inv_id, po_id = (x["document_id"] for x in body["results"])

    queued = rex.get(f"/api/w/acme-ops/documents/{inv_id}").json()
    assert queued["status"] == "queued" and queued["job"]["progress"]["completed"] == 0

    assert run_worker() == 2

    inv = rex.get(f"/api/w/acme-ops/documents/{inv_id}").json()
    assert inv["status"] == "needs_review" and inv["doc_type"] == "invoice" and inv["page_count"] == 3
    assert inv["job"]["status"] == "succeeded" and inv["job"]["progress"]["percent"] == 100
    f = _fields(inv)
    total = f["total"]
    assert total["value"]["minor"] == 2050244
    assert {i["code"] for i in total["issues"]} >= {"total_mismatch", "conflicting_values"}
    assert total["evidence"]["page"] == 3 and total["evidence"]["boxes"], "PDF text layer gives real boxes"
    assert any(b["code"] == "total_mismatch" for b in inv["blockers"])

    # the evidence page is real: text and words for page 3 contain the printed total
    page = rex.get(f"/api/w/acme-ops/documents/{inv_id}/pages/3").json()
    assert "20,502.44" in page["text"] and page["words"]
    img = rex.get(f"/api/w/acme-ops/documents/{inv_id}/pages/3/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert img.headers["x-content-type-options"] == "nosniff"

    # approval is blocked while the total does not reconcile
    blocked = rex.post(f"/api/w/acme-ops/documents/{inv_id}/approve", json={"expected_revision": inv["revision"]})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "approval_blocked"

    # correct the total with a reason; original extraction is preserved
    r = rex.patch(
        f"/api/w/acme-ops/documents/{inv_id}/fields/{total['id']}",
        json={
            "action": "correct",
            "value": "20052.44",
            "reason": "Ledger lines sum to 20,052.44; printed total transposed",
            "expected_revision": total["revision"],
        },
    )
    assert r.status_code == 200, (inv["revision"], r.text)
    out = r.json()
    assert out["field"]["review_status"] == "corrected"
    assert out["field"]["value"]["minor"] == 2005244 and out["field"]["raw_value"]["minor"] == 2050244
    assert not [b for b in out["blockers"] if b["code"] == "total_mismatch"]

    inv = rex.get(f"/api/w/acme-ops/documents/{inv_id}").json()
    r = rex.post(f"/api/w/acme-ops/documents/{inv_id}/approve", json={"expected_revision": inv["revision"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["approved_by"]["display_name"] == "Rex Reviewer"

    po = rex.get(f"/api/w/acme-ops/documents/{po_id}").json()
    assert po["status"] == "ready" and _fields(po)["po_number"]["value"] == "PO-2026-0418"
    rex.post(f"/api/w/acme-ops/documents/{po_id}/approve", json={"expected_revision": po["revision"]})

    # export CSV with an idempotency key; the same key returns the same export
    r = rex.post("/api/w/acme-ops/exports", json={"format": "csv"}, headers={"Idempotency-Key": "golden-1"})
    assert r.status_code == 200 and r.json()["created"] is True
    again = rex.post("/api/w/acme-ops/exports", json={"format": "csv"}, headers={"Idempotency-Key": "golden-1"})
    assert again.json()["id"] == r.json()["id"] and again.json()["created"] is False
    link = rex.get(f"/api/w/acme-ops/exports/{r.json()['id']}/download").json()["url"]
    dl = rex.get(link)
    assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(dl.content.decode("utf-8-sig"), newline="")))
    inv_rows = [x for x in rows if x["reference"] == "TFS-2219"]
    assert len(inv_rows) == 36 and {x["total"] for x in inv_rows} == {"20052.44"}
    assert {x["reference"] for x in rows} == {"TFS-2219", "PO-2026-0418"}

    # audit trail: upload, correction (with actor and reason), approval, export
    hist = rex.get(f"/api/w/acme-ops/documents/{inv_id}/history").json()
    edit = next(h for h in hist if h["kind"] == "edit" and h["field_key"] == "total")
    assert edit["actor"]["display_name"] == "Rex Reviewer" and "transposed" in edit["reason"]
    assert edit["old_value"]["minor"] == 2050244 and edit["new_value"]["minor"] == 2005244
    assert {"document.uploaded", "document.approved"} <= {h["action"] for h in hist}

    # search a PO line item: the hit cites the PO's page
    s = rex.get("/api/w/acme-ops/search", params={"q": "ergonomic task chair"}).json()
    assert s["results"] and s["results"][0]["document_id"] == po_id and s["results"][0]["page"] == 1
    assert any(seg["hl"] for seg in s["results"][0]["snippet"])

    # answer with a valid citation pointing at the right document and page
    a = rex.post("/api/w/acme-ops/ask", json={"question": "How many ergonomic task chairs were ordered?"}).json()
    assert a["status"] == "answered"
    c = a["citations"][0]
    assert c["valid"] and c["document_id"] == po_id and c["page"] == 1 and "12" in c["quote"]
    pg = rex.get(f"/api/w/acme-ops/documents/{c['document_id']}/pages/{c['page']}").json()
    assert pg["text"][c["start"] : c["end"]] == c["quote"]

    # unsupported question -> abstention, no citations
    a = rex.post("/api/w/acme-ops/ask", json={"question": "What is the parental leave entitlement?"}).json()
    assert a["status"] == "insufficient_evidence" and a["citations"] == []
