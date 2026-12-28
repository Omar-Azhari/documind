"""Review workflow beyond the golden path: assignment, priority, comments, template versions, reprocessing,
run comparison and the approval webhook to the local accounting sandbox."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from tests.conftest import GOLDEN_PO, run_worker, upload

WS = "/api/w/acme-ops"


def test_assignment_comments_reprocess_and_webhook(
    app_client: Any, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    rex, ann, val = app_client("reviewer"), app_client("admin"), app_client("viewer")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    assert run_worker() == 1
    po = rex.get(f"{WS}/documents/{doc_id}").json()

    # assignment and priority use the document revision like every other document write
    r = rex.patch(
        f"{WS}/documents/{doc_id}",
        json={"expected_revision": po["revision"], "assignee_id": str(world["reviewer"].id), "priority": 1},
    )
    assert r.status_code == 200, r.text
    po = rex.get(f"{WS}/documents/{doc_id}").json()
    assert po["assignee"]["display_name"] == "Rex Reviewer" and po["priority"] == 1  # 1 = high
    stale = rex.patch(f"{WS}/documents/{doc_id}", json={"expected_revision": po["revision"] - 1, "priority": 3})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_revision"
    mine = rex.get(f"{WS}/documents", params={"assignee": "me"}).json()
    assert [d["id"] for d in mine["items"]] == [doc_id]

    # comments: reviewers can write, viewers can read but not write
    r = rex.post(f"{WS}/documents/{doc_id}/comments", json={"body": "Confirm the delivery date with the buyer"})
    assert r.status_code == 201, r.text
    assert val.post(f"{WS}/documents/{doc_id}/comments", json={"body": "hi"}).status_code == 403
    comments = val.get(f"{WS}/documents/{doc_id}/comments").json()
    assert [c["body"] for c in comments] == ["Confirm the delivery date with the buyer"]

    # publish a new template version and reprocess with it; the earlier run stays available
    template = next(t for t in ann.get(f"{WS}/templates").json() if t["doc_type"] == "purchase_order")
    schema = copy.deepcopy(next(v for v in template["versions"] if v["is_current"])["schema_def"])
    schema.setdefault("description", "")
    schema["description"] = (schema["description"] + " Reviewed for the 2027 supplier list.").strip()
    r = ann.post(f"{WS}/templates/{template['id']}/versions", json={"schema_def": schema, "notes": "wording"})
    assert r.status_code == 201, r.text
    new_version = next(v for v in r.json()["versions"] if v["is_current"])
    assert new_version["version_no"] == template["current_version_no"] + 1

    r = rex.post(f"{WS}/documents/{doc_id}/reprocess", json={"template_version_id": new_version["id"]})
    assert r.status_code == 202, r.text
    assert run_worker() == 1
    runs = rex.get(f"{WS}/documents/{doc_id}/runs").json()
    assert len(runs) == 2
    older = runs[-1]
    old_fields = {f["key"]: f for f in rex.get(f"{WS}/documents/{doc_id}/runs/{older['id']}/fields").json()}
    assert old_fields["po_number"]["value"] == "PO-2026-0418"

    # approval webhook goes to the sandbox receiver; route the worker's HTTP call to the in-process app
    r = ann.put(
        f"{WS}/integrations/accounting-sandbox",
        json={"enabled": True, "url": "http://127.0.0.1:8010/api/sandbox/accounting/receive"},
    )
    assert r.status_code == 200, r.text

    def fake_post(url: str, content: bytes, headers: dict[str, str], **_: Any) -> Any:
        assert url.endswith("/api/sandbox/accounting/receive")
        return rex.c.post("/api/sandbox/accounting/receive", content=content, headers=headers)

    monkeypatch.setattr("app.domain.webhooks.httpx.post", fake_post)
    po = rex.get(f"{WS}/documents/{doc_id}").json()
    r = rex.post(f"{WS}/documents/{doc_id}/approve", json={"expected_revision": po["revision"]})
    assert r.status_code == 200, r.text
    assert run_worker() == 1
    integ = ann.get(f"{WS}/integrations").json()
    assert integ["deliveries"][0]["status"] == "delivered"
    assert integ["receipts"][0]["signature_valid"] is True
