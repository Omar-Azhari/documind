"""Evaluation harness over the versioned synthetic corpus (eval/corpus/v1).

The run uploads every corpus file into an isolated sandbox workspace and pushes it through the *same* queue and
pipeline as user uploads, then scores what the pipeline produced. Nothing here is estimated: every metric is a
count over executed results and is stored with the run configuration and per-item outcomes.

Normalisation used for field matching (also written into each run's config):
* strings/identifiers: Unicode NFKC, case-folded, whitespace collapsed, trailing '.' removed
* dates: ISO 8601 equality; money: currency equal AND minor units equal (exact, tolerance 0)
* line items: a predicted row matches an expected row when description (normalised), quantity (decimal) and
  amount (minor units) are equal; matching is one-to-one in order
Metrics
* precision = correct / predicted (a value was produced), recall = correct / expected (a value exists in truth)
* coverage  = predicted / applicable; spurious = predicted where the truth is "absent"
* retrieval: recall@k (k = 1, 3, 5) and MRR over labelled queries, for lexical, vector and hybrid modes
* QA: answer correctness for answerable questions (expected text in answer + a valid citation to the expected
  document/page), abstention accuracy for unanswerable ones, and citation validity
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import unicodedata
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.adapters.embeddings import get_embedder
from app.adapters.storage import get_storage
from app.core.config import REPO_ROOT, get_settings
from app.db.models import (
    Citation,
    Document,
    DocumentVersion,
    EvalDataset,
    EvalItemResult,
    EvalRun,
    ExtractedField,
    Membership,
    User,
    Workspace,
)
from app.db.session import new_session
from app.domain.extraction.deterministic import VERSION as RULES_VERSION
from app.domain.qa import ask
from app.domain.search import search
from app.domain.template_store import ensure_default_templates
from app.domain.uploads import ingest_upload

CORPUS = REPO_ROOT / "eval" / "corpus" / "v1"
RESULTS_DIR = REPO_ROOT / "eval" / "results"
SANDBOX_SLUG = "eval-sandbox"
FLAG_CODES = [
    "total_mismatch",
    "conflicting_values",
    "missing_required",
    "untrusted_instructions",
    "ambiguous_date",
    "ocr_unavailable",
]


def _norm_text(v: Any) -> str:
    s = unicodedata.normalize("NFKC", str(v)).casefold()
    return re.sub(r"\s+", " ", s).strip().rstrip(".")


def values_match(field_type: str, expected: Any, actual: Any) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if field_type == "money" or (isinstance(expected, dict) and "minor" in expected):
        return (
            isinstance(actual, dict)
            and actual.get("currency") == expected.get("currency")
            and actual.get("minor") == expected.get("minor")
        )
    if field_type == "date":
        return str(actual) == str(expected)
    return _norm_text(actual) == _norm_text(expected)


def rows_match(exp: dict[str, Any], act: dict[str, Any]) -> bool:
    try:
        qty_ok = Decimal(str(exp.get("quantity"))) == Decimal(str(act.get("quantity")))
    except Exception:
        qty_ok = False
    return (
        _norm_text(exp.get("description", "")) == _norm_text(act.get("description", ""))
        and qty_ok
        and values_match("money", exp.get("amount"), act.get("amount"))
    )


def _git_sha() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607 - git from PATH, fixed arguments
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def load_manifest() -> dict[str, Any]:
    return json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))


def ensure_dataset(db: Session, manifest: dict[str, Any]) -> EvalDataset:
    ds = db.scalar(
        select(EvalDataset).where(EvalDataset.name == manifest["name"], EvalDataset.version == manifest["version"])
    )
    if ds is None:
        ds = EvalDataset(
            name=manifest["name"],
            version=manifest["version"],
            description=manifest.get("description", ""),
            checksum=manifest["checksum"],
            item_count=len(manifest["items"]),
            query_count=len(manifest["retrieval_queries"]) + len(manifest["qa_queries"]),
            manifest=manifest,
        )
        db.add(ds)
    elif ds.checksum != manifest["checksum"]:
        ds.checksum, ds.manifest = manifest["checksum"], manifest
        ds.item_count = len(manifest["items"])
    db.flush()
    return ds


def _sandbox(db: Session) -> tuple[Workspace, User]:
    ws = db.scalar(select(Workspace).where(Workspace.slug == SANDBOX_SLUG))
    if ws is None:
        ws = Workspace(
            slug=SANDBOX_SLUG,
            name="Evaluation sandbox",
            is_sandbox=True,
            settings={"date_order": "DMY"},
        )
        db.add(ws)
        db.flush()
    user = db.scalar(select(User).where(User.email == "eval-runner@documind.local"))
    if user is None:
        user = User(
            email="eval-runner@documind.local", display_name="Evaluation runner", password_hash=None, is_active=False
        )
        db.add(user)
        db.flush()
    if not db.scalar(select(Membership).where(Membership.workspace_id == ws.id, Membership.user_id == user.id)):
        db.add(Membership(workspace_id=ws.id, user_id=user.id, role="admin"))
    ensure_default_templates(db, ws, user)
    return ws, user


def _wipe_sandbox(db: Session, ws: Workspace) -> None:
    storage = get_storage()
    for v in db.scalars(select(DocumentVersion).where(DocumentVersion.workspace_id == ws.id)):
        storage.delete_prefix(v.storage_key.rsplit("/", 1)[0] + "/")
    db.execute(delete(Document).where(Document.workspace_id == ws.id))


def create_run(db: Session, triggered_by: str) -> EvalRun:
    manifest = load_manifest()
    ds = ensure_dataset(db, manifest)
    settings = get_settings()
    embedder = get_embedder()
    run = EvalRun(
        dataset_id=ds.id,
        status="queued",
        triggered_by=triggered_by,
        config={
            "dataset": f"{manifest['name']}@{manifest['version']}",
            "corpus_checksum": manifest["checksum"],
            "extraction_provider": "deterministic",
            "extraction_version": RULES_VERSION,
            "ocr_provider": settings.ocr_provider,
            "embedding_model": embedder.name if embedder else None,
            "retrieval_k": [1, 3, 5],
            "git_sha": _git_sha(),
            "normalisation": manifest.get("normalisation"),
        },
    )
    db.add(run)
    db.flush()
    return run


def execute(run_id: uuid.UUID, worker_id: str = "eval-runner", timeout_s: int = 600) -> EvalRun:
    """Run the evaluation end to end. Uses its own sessions; safe to call from the CLI or a worker job."""
    from app.worker.runner import drain

    started = time.monotonic()
    manifest = load_manifest()
    with new_session() as db:
        run = db.get(EvalRun, run_id)
        assert run is not None
        run.status = "running"
        ws, user = _sandbox(db)
        _wipe_sandbox(db, ws)
        db.commit()
        ws_id, user_id = ws.id, user.id
    key_to_doc: dict[str, uuid.UUID] = {}
    try:
        with new_session() as db:
            ws_row, user_row = db.get(Workspace, ws_id), db.get(User, user_id)
            assert ws_row is not None and user_row is not None
            ws, user = ws_row, user_row
            for item in manifest["items"]:
                data = (CORPUS / item["file"]).read_bytes()
                res = ingest_upload(
                    db,
                    workspace=ws,
                    user=user,
                    filename=Path(item["file"]).name,
                    data=data,
                    duplicate_policy="new_version",
                )
                if res.document_id:
                    key_to_doc[item["key"]] = res.document_id
            db.commit()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            drain(worker_id, workspace_id=ws_id)
            with new_session() as db:
                pending = db.scalar(
                    select(Document.id).where(
                        Document.workspace_id == ws_id, Document.status.in_(("queued", "processing"))
                    )
                )
            if pending is None:
                break
            time.sleep(1)
        with new_session() as db:
            run = db.get(EvalRun, run_id)
            assert run is not None
            ws_row, user_row = db.get(Workspace, ws_id), db.get(User, user_id)
            assert ws_row is not None and user_row is not None
            ws, user = ws_row, user_row
            metrics = _score(db, run, ws, user, manifest, key_to_doc)
            run.metrics = metrics
            run.status = "succeeded"
            run.finished_at = datetime.now(UTC)
            run.duration_ms = int((time.monotonic() - started) * 1000)
            db.commit()
            _write_report(run, metrics)
            return run
    except Exception as exc:
        with new_session() as db:
            run = db.get(EvalRun, run_id)
            if run is not None:
                run.status = "failed"
                run.error = f"{type(exc).__name__}: {exc}"[:2000]
                run.finished_at = datetime.now(UTC)
                db.commit()
        raise


def _score(
    db: Session, run: EvalRun, ws: Workspace, user: User, manifest: dict[str, Any], key_to_doc: dict[str, uuid.UUID]
) -> dict[str, Any]:
    results: list[EvalItemResult] = []
    field_stats: dict[str, dict[str, int]] = {}
    row_stats = {"expected": 0, "predicted": 0, "matched": 0}
    flag_stats = {c: {"tp": 0, "fp": 0, "fn": 0} for c in FLAG_CODES}
    cls = {"correct": 0, "total": 0}
    by_category: dict[str, dict[str, int]] = {}
    for item in manifest["items"]:
        doc = db.get(Document, key_to_doc.get(item["key"])) if item["key"] in key_to_doc else None
        exp = item["expected"]
        cat = item["category"]
        bc = by_category.setdefault(cat, {"items": 0, "fields_correct": 0, "fields_total": 0})
        bc["items"] += 1
        cls["total"] += 1
        actual_type = doc.doc_type if doc else None
        ok_type = actual_type == exp["doc_type"]
        cls["correct"] += ok_type
        results.append(
            EvalItemResult(
                run_id=run.id,
                item_key=item["key"],
                category=cat,
                kind="classification",
                expected=exp["doc_type"],
                actual=actual_type,
                outcome="correct" if ok_type else "wrong",
                failure_category=None
                if ok_type
                else ("ocr_unavailable" if item.get("requires_ocr") else "misclassified"),
                details={"document_id": str(doc.id) if doc else None, "status": doc.status if doc else None},
            )
        )
        flags = {f["code"] for f in (doc.flags if doc else [])}
        for code in FLAG_CODES:
            want, got = code in item.get("expected_flags", []), code in flags
            if want and got:
                flag_stats[code]["tp"] += 1
            elif got and not want:
                flag_stats[code]["fp"] += 1
            elif want and not got:
                flag_stats[code]["fn"] += 1
            if want or got:
                results.append(
                    EvalItemResult(
                        run_id=run.id,
                        item_key=item["key"],
                        category=cat,
                        kind="flag",
                        field_key=code,
                        expected=want,
                        actual=got,
                        outcome="correct" if want == got else ("missed" if want else "spurious"),
                        failure_category=None
                        if want == got
                        else (
                            "ocr_unavailable"
                            if item.get("requires_ocr") and want
                            else "flag_missed"
                            if want
                            else "false_flag"
                        ),
                        details={"document_id": str(doc.id) if doc else None},
                    )
                )
        if exp["doc_type"] not in ("invoice", "purchase_order"):
            continue
        fields = {}
        if doc and doc.active_run_id:
            fields = {
                f.field_key: f
                for f in db.scalars(select(ExtractedField).where(ExtractedField.run_id == doc.active_run_id))
            }
        for key, expected in exp["fields"].items():
            st = field_stats.setdefault(
                key, {"applicable": 0, "expected": 0, "predicted": 0, "correct": 0, "correct_absent": 0, "spurious": 0}
            )
            f = fields.get(key)
            actual = f.current_value if f else None
            ftype = f.value_type if f else ("money" if isinstance(expected, dict) else "string")
            st["applicable"] += 1
            if expected is not None:
                st["expected"] += 1
            if actual is not None:
                st["predicted"] += 1
            match = values_match(ftype, expected, actual)
            if expected is not None and match:
                st["correct"] += 1
            if expected is None and actual is None:
                st["correct_absent"] += 1
            if expected is None and actual is not None:
                st["spurious"] += 1
            bc["fields_total"] += 1
            bc["fields_correct"] += match
            if match:
                outcome, failure = "correct", None
            elif actual is None:
                outcome = "missed"
                failure = "ocr_unavailable" if item.get("requires_ocr") else "not_extracted"
            elif expected is None:
                outcome, failure = "spurious", "value_where_absent"
            else:
                outcome, failure = "wrong", "wrong_value"
            results.append(
                EvalItemResult(
                    run_id=run.id,
                    item_key=item["key"],
                    category=cat,
                    kind="field",
                    field_key=key,
                    expected=expected,
                    actual=actual,
                    outcome=outcome,
                    failure_category=failure,
                    details={
                        "document_id": str(doc.id) if doc else None,
                        "confidence": float(f.confidence) if f and f.confidence is not None else None,
                        "evidence_page": (f.evidence or {}).get("page") if f else None,
                        "issues": [i["code"] for i in (f.issues if f else [])],
                    },
                )
            )
        exp_rows = exp.get("line_items") or []
        act_rows = (fields["line_items"].current_value if "line_items" in fields else None) or []
        matched = sum(1 for e, a in zip(exp_rows, act_rows, strict=False) if rows_match(e, a))
        row_stats["expected"] += len(exp_rows)
        row_stats["predicted"] += len(act_rows)
        row_stats["matched"] += matched
        if exp_rows or act_rows:
            results.append(
                EvalItemResult(
                    run_id=run.id,
                    item_key=item["key"],
                    category=cat,
                    kind="line_items",
                    field_key="line_items",
                    expected={"rows": len(exp_rows)},
                    actual={"rows": len(act_rows), "matched": matched},
                    outcome="correct"
                    if matched == len(exp_rows) == len(act_rows)
                    else "partial"
                    if matched
                    else "wrong",
                    failure_category=None
                    if matched == len(exp_rows) == len(act_rows)
                    else ("ocr_unavailable" if item.get("requires_ocr") else "row_mismatch"),
                    details={"document_id": str(doc.id) if doc else None},
                )
            )

    retrieval: dict[str, Any] = {}
    for mode in ("lexical", "vector", "hybrid"):
        hits_at = {1: 0, 3: 0, 5: 0}
        rr = 0.0
        for q in manifest["retrieval_queries"]:
            res = search(db, ws.id, q["query"], mode=mode, limit=5)["results"]
            target = key_to_doc.get(q["item"])
            rank = next(
                (
                    i + 1
                    for i, r in enumerate(res)
                    if r["document_id"] == str(target)
                    and r["page"] == q["page"]
                    and q["contains"].lower() in r["text"].lower()
                ),
                None,
            )
            for k in hits_at:
                hits_at[k] += 1 if rank and rank <= k else 0
            rr += 1 / rank if rank else 0
            if mode == "hybrid":
                results.append(
                    EvalItemResult(
                        run_id=run.id,
                        item_key=q["id"],
                        category="retrieval",
                        kind="retrieval",
                        field_key=None,
                        expected={"item": q["item"], "page": q["page"], "contains": q["contains"], "query": q["query"]},
                        actual={"rank": rank, "top": [{"title": r["title"], "page": r["page"]} for r in res[:3]]},
                        outcome="correct" if rank == 1 else ("partial" if rank else "missed"),
                        failure_category=None if rank == 1 else ("ranked_low" if rank else "not_retrieved"),
                        details={"document_id": str(target) if target else None},
                    )
                )
        n = len(manifest["retrieval_queries"]) or 1
        retrieval[mode] = {
            "queries": n,
            **{f"recall@{k}": round(v / n, 3) for k, v in hits_at.items()},
            "mrr": round(rr / n, 3),
        }

    qa_stats = {
        "answerable": 0,
        "answered_correctly": 0,
        "unanswerable": 0,
        "abstained_correctly": 0,
        "citations": 0,
        "citations_valid": 0,
    }
    for q in manifest["qa_queries"]:
        answer = ask(db, ws, user, q["question"])
        cits = db.scalars(select(Citation).where(Citation.answer_id == answer.id)).all()
        qa_stats["citations"] += len(cits)
        qa_stats["citations_valid"] += sum(1 for c in cits if c.valid)
        if q["answerable"]:
            qa_stats["answerable"] += 1
            target = key_to_doc.get(q["item"])
            cited = any(c.valid and c.document_id == target and c.page_no == q["page"] for c in cits)
            ok = answer.status == "answered" and q["expect_in_answer"].lower() in answer.text.lower() and cited
            qa_stats["answered_correctly"] += ok
            failure = (
                None
                if ok
                else (
                    "abstained"
                    if answer.status != "answered"
                    else "wrong_citation"
                    if not cited
                    else "answer_missing_expected_text"
                )
            )
        else:
            qa_stats["unanswerable"] += 1
            ok = answer.status == "insufficient_evidence"
            qa_stats["abstained_correctly"] += ok
            failure = None if ok else "answered_unanswerable"
        results.append(
            EvalItemResult(
                run_id=run.id,
                item_key=q["id"],
                category="qa",
                kind="qa",
                field_key=None,
                expected={
                    "question": q["question"],
                    "answerable": q["answerable"],
                    "expect": q.get("expect_in_answer"),
                },
                actual={
                    "status": answer.status,
                    "text": answer.text[:500],
                    "citations": [{"label": c.label, "page": c.page_no, "valid": c.valid} for c in cits],
                },
                outcome="correct" if ok else "wrong",
                failure_category=failure,
                details={"answer_id": str(answer.id), "reason": (answer.retrieval or {}).get("reason")},
            )
        )

    db.add_all(results)

    def ratio(a: int, b: int) -> float | None:
        return round(a / b, 3) if b else None

    fields_out = {}
    for key, st in field_stats.items():
        fields_out[key] = {
            **st,
            "precision": ratio(st["correct"], st["predicted"]),
            "recall": ratio(st["correct"], st["expected"]),
            "accuracy": ratio(st["correct"] + st["correct_absent"], st["applicable"]),
            "coverage": ratio(st["predicted"], st["applicable"]),
        }
    total_correct = sum(st["correct"] + st["correct_absent"] for st in field_stats.values())
    total_applicable = sum(st["applicable"] for st in field_stats.values())
    micro_p = ratio(
        sum(st["correct"] for st in field_stats.values()), sum(st["predicted"] for st in field_stats.values())
    )
    micro_r = ratio(
        sum(st["correct"] for st in field_stats.values()), sum(st["expected"] for st in field_stats.values())
    )
    flags_out = {
        c: {**v, "precision": ratio(v["tp"], v["tp"] + v["fp"]), "recall": ratio(v["tp"], v["tp"] + v["fn"])}
        for c, v in flag_stats.items()
    }
    return {
        "dataset": {
            "items": len(manifest["items"]),
            "extraction_items": sum(
                1 for i in manifest["items"] if i["expected"]["doc_type"] in ("invoice", "purchase_order")
            ),
            "retrieval_queries": len(manifest["retrieval_queries"]),
            "qa_queries": len(manifest["qa_queries"]),
            "requires_ocr": sum(1 for i in manifest["items"] if i.get("requires_ocr")),
        },
        "classification": {**cls, "accuracy": ratio(cls["correct"], cls["total"])},
        "fields": {
            "micro_precision": micro_p,
            "micro_recall": micro_r,
            "field_accuracy": ratio(total_correct, total_applicable),
            "per_field": fields_out,
        },
        "line_items": {
            **row_stats,
            "precision": ratio(row_stats["matched"], row_stats["predicted"]),
            "recall": ratio(row_stats["matched"], row_stats["expected"]),
        },
        "flags": flags_out,
        "by_category": {
            k: {**v, "field_accuracy": ratio(v["fields_correct"], v["fields_total"])} for k, v in by_category.items()
        },
        "retrieval": retrieval,
        "qa": {
            **qa_stats,
            "answer_accuracy": ratio(qa_stats["answered_correctly"], qa_stats["answerable"]),
            "abstention_accuracy": ratio(qa_stats["abstained_correctly"], qa_stats["unanswerable"]),
            "citation_validity": ratio(qa_stats["citations_valid"], qa_stats["citations"]),
        },
    }


def _write_report(run: EvalRun, metrics: dict[str, Any]) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": str(run.id),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "duration_ms": run.duration_ms,
        "config": run.config,
        "metrics": metrics,
    }
    (RESULTS_DIR / "latest.json").write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    f = metrics["fields"]
    lines = [
        "# DocuMind evaluation report",
        "",
        f"Run `{run.id}` finished {payload['finished_at']} in {run.duration_ms} ms.",
        f"Dataset `{run.config['dataset']}` (checksum `{run.config['corpus_checksum'][:12]}`), "
        f"extraction `{run.config['extraction_provider']}/{run.config['extraction_version']}`, "
        f"OCR `{run.config['ocr_provider']}`, embeddings `{run.config['embedding_model']}`, "
        f"git `{run.config['git_sha']}`.",
        "",
        "These numbers are measured on a small synthetic corpus that was also used while building the rules. "
        "Treat them as a regression suite, not as evidence of accuracy on real documents.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Documents / extraction documents | {metrics['dataset']['items']} / "
        f"{metrics['dataset']['extraction_items']} |",
        f"| Classification accuracy | {metrics['classification']['accuracy']} |",
        f"| Field micro precision / recall | {f['micro_precision']} / {f['micro_recall']} |",
        f"| Field accuracy (incl. correct absences) | {f['field_accuracy']} |",
        f"| Line-item row precision / recall | {metrics['line_items']['precision']} / "
        f"{metrics['line_items']['recall']} |",
    ]
    for mode, r in metrics["retrieval"].items():
        lines.append(
            f"| Retrieval {mode} recall@1/3/5, MRR | {r['recall@1']} / {r['recall@3']} / {r['recall@5']}, {r['mrr']} |"
        )
    qa = metrics["qa"]
    lines += [
        f"| QA answer accuracy ({qa['answerable']} answerable) | {qa['answer_accuracy']} |",
        f"| QA abstention accuracy ({qa['unanswerable']} unanswerable) | {qa['abstention_accuracy']} |",
        f"| Citation validity ({qa['citations']} citations) | {qa['citation_validity']} |",
        "",
        "## Per-field",
        "",
        "| Field | Applicable | Precision | Recall | Accuracy |",
        "|---|---|---|---|---|",
    ]
    for key, st in f["per_field"].items():
        lines.append(f"| {key} | {st['applicable']} | {st['precision']} | {st['recall']} | {st['accuracy']} |")
    lines += ["", "## Flags", "", "| Flag | TP | FP | FN | Precision | Recall |", "|---|---|---|---|---|---|"]
    for code, v in metrics["flags"].items():
        lines.append(f"| {code} | {v['tp']} | {v['fp']} | {v['fn']} | {v['precision']} | {v['recall']} |")
    (RESULTS_DIR / "latest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
