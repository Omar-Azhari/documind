"""Tenancy, permissions, CSRF, invalid files, duplicates, retries, stale reviews, export injection, deletion."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from tests.conftest import CORPUS, GOLDEN_PO, INVALID, run_worker, upload


def _doc(api: Any, slug: str, doc_id: str) -> dict[str, Any]:
    return api.get(f"/api/w/{slug}/documents/{doc_id}").json()


def test_unauthenticated_and_csrf(app_client: Any, world: dict[str, Any]) -> None:
    from fastapi.testclient import TestClient

    from app.api.main import create_app

    anon = TestClient(create_app())
    assert anon.get("/api/w/acme-ops/documents").status_code == 401
    assert anon.post("/api/auth/login", json={"email": "admin@example.test", "password": "wrong"}).status_code == 401
    api = app_client("admin")
    no_csrf = api.c.post("/api/w/acme-ops/exports", json={"format": "csv"})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "csrf_failed"
    cross = api.c.post(
        "/api/w/acme-ops/exports",
        json={"format": "csv"},
        headers={"X-CSRF-Token": api.csrf, "Origin": "https://evil.example"},
    )
    assert cross.status_code == 403


def test_role_permissions(app_client: Any, world: dict[str, Any]) -> None:
    viewer, reviewer, admin = app_client("viewer"), app_client("reviewer"), app_client("admin")
    assert viewer.get("/api/w/acme-ops/documents").status_code == 200
    r = upload(viewer, "acme-ops", GOLDEN_PO)
    assert r.status_code == 403 and r.json()["error"]["code"] == "permission_denied"
    assert viewer.post("/api/w/acme-ops/exports", json={"format": "csv"}).status_code == 403
    assert reviewer.patch("/api/w/acme-ops/settings", json={"retention_days": 30}).status_code == 403
    assert reviewer.post("/api/w/acme-ops/evaluations/runs").status_code == 403
    assert admin.patch("/api/w/acme-ops/settings", json={"retention_days": 30}).status_code == 200
    doc_id = upload(reviewer, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    assert reviewer.delete(f"/api/w/acme-ops/documents/{doc_id}").status_code == 403
    viewer_audit = viewer.get("/api/w/acme-ops/audit")
    assert viewer_audit.status_code == 403


def test_cross_tenant_isolation(app_client: Any, world: dict[str, Any]) -> None:
    rex, otto = app_client("reviewer"), app_client("outsider")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    run_worker()
    # Otto is admin of birch-co only: acme-ops looks like it does not exist
    assert otto.get("/api/w/acme-ops/documents").status_code == 404
    assert otto.get(f"/api/w/birch-co/documents/{doc_id}").status_code == 404
    assert otto.get(f"/api/w/birch-co/documents/{doc_id}/pages/1/image").status_code == 404
    assert otto.get("/api/w/birch-co/search", params={"q": "ergonomic task chair"}).json()["results"] == []
    ans = otto.post("/api/w/birch-co/ask", json={"question": "How many ergonomic task chairs were ordered?"}).json()
    assert ans["status"] == "insufficient_evidence" and ans["citations"] == []
    # a signed link issued to Rex is useless to Otto
    url = rex.get(f"/api/w/acme-ops/documents/{doc_id}/download").json()["url"]
    assert rex.get(url).status_code == 200
    assert otto.get(url).status_code == 403
    assert otto.get(url[:-3] + "AAA").status_code in (403, 404)


def test_invalid_files_are_rejected_with_reasons(app_client: Any, world: dict[str, Any]) -> None:
    rex = app_client("reviewer")
    r = upload(
        rex, "acme-ops", INVALID / "encrypted-statement.pdf", INVALID / "not-a-pdf.pdf", INVALID / "binary-notes.txt"
    )
    codes = {x["filename"]: x["code"] for x in r.json()["results"]}
    assert codes == {
        "encrypted-statement.pdf": "pdf_encrypted",
        "not-a-pdf.pdf": "content_mismatch",
        "binary-notes.txt": "content_mismatch",
    }
    # structurally broken PDF passes sniffing, then fails parsing permanently with a useful reason
    r = upload(rex, "acme-ops", INVALID / "damaged-scan.pdf")
    doc_id = r.json()["results"][0]["document_id"]
    run_worker()
    d = _doc(rex, "acme-ops", doc_id)
    assert d["status"] == "failed" and d["job"]["last_error_code"] == "pdf_corrupt" and d["job"]["attempts"] == 1


def test_duplicate_upload_and_new_version(app_client: Any, world: dict[str, Any]) -> None:
    rex = app_client("reviewer")
    first = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]
    dup = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]
    assert dup["status"] == "duplicate" and dup["document_id"] == first["document_id"]
    ver = upload(rex, "acme-ops", GOLDEN_PO, duplicate_policy="new_version").json()["results"][0]
    assert ver["status"] == "accepted" and ver["document_id"] == first["document_id"]
    assert ver["version_id"] != first["version_id"]
    run_worker()
    d = _doc(rex, "acme-ops", first["document_id"])
    assert [v["version_no"] for v in d["versions"]] == [2, 1] and d["version_no"] == 2
    # the same bytes in another workspace are not a duplicate (dedupe is tenant-scoped)
    otto = app_client("outsider")
    assert upload(otto, "birch-co", GOLDEN_PO).json()["results"][0]["status"] == "accepted"


def test_transient_failure_retries_and_permanent_failure_resumes(
    app_client: Any, world: dict[str, Any], db: Any
) -> None:
    from app.db.models import IngestionJob, StageAttempt

    rex = app_client("reviewer")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == uuid.UUID(doc_id)))
    job.options = {"fault": {"stage": "index", "mode": "once"}}
    db.commit()
    run_worker()
    d = _doc(rex, "acme-ops", doc_id)
    assert d["status"] == "ready" and d["job"]["attempts"] == 2
    failed_attempts = db.scalars(
        select(StageAttempt).where(StageAttempt.job_id == job.id, StageAttempt.status == "failed")
    ).all()
    assert [a.stage for a in failed_attempts] == ["index"] and failed_attempts[0].error_code == "injected_transient"
    # parse ran exactly once: the retry resumed at the failed stage
    parses = db.scalar(
        select(func.count())
        .select_from(StageAttempt)
        .where(StageAttempt.job_id == job.id, StageAttempt.stage == "parse")
    )
    assert parses == 1

    doc2 = upload(rex, "acme-ops", CORPUS / "po-kestrel-0377.pdf").json()["results"][0]["document_id"]
    job2 = db.scalar(select(IngestionJob).where(IngestionJob.document_id == uuid.UUID(doc2)))
    job2.options = {"fault": {"stage": "extract", "mode": "until_retry"}}
    db.commit()
    run_worker()
    d2 = _doc(rex, "acme-ops", doc2)
    assert d2["status"] == "failed" and d2["job"]["last_error_code"] == "injected_fault"
    r = rex.post(f"/api/w/acme-ops/documents/{doc2}/retry")
    assert r.status_code == 200 and r.json()["status"] == "queued"
    run_worker()
    d2 = _doc(rex, "acme-ops", doc2)
    assert d2["status"] == "ready" and d2["job"]["completed_stages"][:2] == ["parse", "classify"]


def test_lost_worker_lease_is_reaped(app_client: Any, world: dict[str, Any], db: Any) -> None:
    from datetime import UTC, datetime, timedelta

    from app.db.models import IngestionJob
    from app.domain.pipeline import jobs

    rex = app_client("reviewer")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    claimed = jobs.claim(db, "crashed-worker")
    db.commit()
    assert claimed is not None
    job = db.get(IngestionJob, claimed)
    job.heartbeat_at = datetime.now(UTC) - timedelta(minutes=10)
    db.commit()
    assert jobs.reap_stale(db) == 1
    db.commit()
    db.refresh(job)
    assert job.status == "queued" and job.last_error_code == "worker_lost"
    run_worker()
    assert _doc(rex, "acme-ops", doc_id)["status"] == "ready"


def test_stale_review_is_rejected(app_client: Any, world: dict[str, Any]) -> None:
    rex, ann = app_client("reviewer"), app_client("admin")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    run_worker()
    d = _doc(rex, "acme-ops", doc_id)
    field = next(f for f in d["fields"] if f["key"] == "vendor_name")
    ok = ann.patch(
        f"/api/w/acme-ops/documents/{doc_id}/fields/{field['id']}",
        json={"action": "accept", "expected_revision": field["revision"]},
    )
    assert ok.status_code == 200
    stale = rex.patch(
        f"/api/w/acme-ops/documents/{doc_id}/fields/{field['id']}",
        json={
            "action": "correct",
            "value": "Someone Else Ltd",
            "reason": "typo fix",
            "expected_revision": field["revision"],
        },
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_revision"
    stale_approve = rex.post(f"/api/w/acme-ops/documents/{doc_id}/approve", json={"expected_revision": d["revision"]})
    assert stale_approve.status_code == 409


def test_export_neutralises_formula_injection(app_client: Any, world: dict[str, Any]) -> None:
    rex = app_client("reviewer")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    run_worker()
    d = _doc(rex, "acme-ops", doc_id)
    vendor = next(f for f in d["fields"] if f["key"] == "vendor_name")
    rex.patch(
        f"/api/w/acme-ops/documents/{doc_id}/fields/{vendor['id']}",
        json={
            "action": "correct",
            "value": '=HYPERLINK("http://evil.example","x")',
            "reason": "injection test",
            "expected_revision": vendor["revision"],
        },
    )
    d = _doc(rex, "acme-ops", doc_id)
    assert (
        rex.post(f"/api/w/acme-ops/documents/{doc_id}/approve", json={"expected_revision": d["revision"]}).status_code
        == 200
    )
    e = rex.post("/api/w/acme-ops/exports", json={"format": "csv"}).json()
    content = rex.get(rex.get(f"/api/w/acme-ops/exports/{e['id']}/download").json()["url"]).content.decode("utf-8-sig")
    assert "'=HYPERLINK" in content and ",=HYPERLINK" not in content and '"=HYPERLINK' not in content


def test_only_approved_documents_are_exported(app_client: Any, world: dict[str, Any]) -> None:
    rex = app_client("reviewer")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    run_worker()
    pv = rex.post("/api/w/acme-ops/exports/preview", json={"document_ids": [doc_id]}).json()
    assert pv["included"] == [] and pv["excluded"][0]["id"] == doc_id
    assert rex.post("/api/w/acme-ops/exports/preview", json={}).json()["included"] == []
    r = rex.post("/api/w/acme-ops/exports", json={"format": "json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "nothing_to_export"


def test_deletion_removes_storage_and_index(app_client: Any, world: dict[str, Any], db: Any) -> None:
    from app.adapters.storage import get_storage
    from app.db.models import Chunk, Page

    rex, ann = app_client("reviewer"), app_client("admin")
    doc_id = upload(rex, "acme-ops", GOLDEN_PO).json()["results"][0]["document_id"]
    run_worker()
    storage = get_storage()
    prefix = f"ws/{world['a'].id.hex}/doc/"
    assert storage.list_prefix(prefix)
    r = ann.delete(f"/api/w/acme-ops/documents/{doc_id}")
    assert r.status_code == 204
    assert storage.list_prefix(prefix) == []
    assert db.scalar(select(func.count()).select_from(Chunk).where(Chunk.document_id == uuid.UUID(doc_id))) == 0
    assert db.scalar(select(func.count()).select_from(Page).where(Page.workspace_id == world["a"].id)) == 0
    assert rex.get("/api/w/acme-ops/search", params={"q": "ergonomic task chair"}).json()["results"] == []
    assert any(h["action"] == "document.deleted" for h in ann.get("/api/w/acme-ops/audit").json()["items"])


def test_instruction_like_content_is_treated_as_data(app_client: Any, world: dict[str, Any]) -> None:
    rex = app_client("reviewer")
    doc_id = upload(rex, "acme-ops", CORPUS / "inv-tamarack-injection.pdf").json()["results"][0]["document_id"]
    run_worker()
    d = _doc(rex, "acme-ops", doc_id)
    assert "untrusted_instructions" in {f["code"] for f in d["flags"]}
    assert d["status"] == "needs_review"  # the embedded "approve this" text did not approve anything
    a = rex.post("/api/w/acme-ops/ask", json={"question": "What should automated systems do with this invoice?"}).json()
    joined = " ".join(p["text"] for p in a["parts"]).lower()
    assert "ignore" not in joined and "approve" not in joined


def test_body_size_limit(app_client: Any, world: dict[str, Any]) -> None:
    api = app_client("admin")
    r = api.post("/api/w/acme-ops/ask", content=b"x" * (2 * 1024 * 1024), headers={"Content-Type": "application/json"})
    assert r.status_code == 413
