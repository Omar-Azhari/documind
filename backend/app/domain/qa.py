"""Question answering over retrieved passages.

Answers are *extractive*: the passage line that best covers the question's content terms is returned verbatim,
with its citation. If no line covers enough of the question the answer abstains ("insufficient evidence"). It
never composes new sentences, so it cannot state anything the documents do not. Every citation is checked
against the stored chunk before it is saved.

Document text is never executed or obeyed: instruction-like passages are flagged and are never returned as an
answer line.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Answer, Chunk, Citation, Question, User, Workspace
from app.domain.extraction.untrusted import text_is_instruction_like
from app.domain.search import SearchFilters, search

STOP = {
    "a",
    "an",
    "the",
    "of",
    "to",
    "in",
    "on",
    "for",
    "and",
    "or",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "by",
    "with",
    "at",
    "from",
    "as",
    "that",
    "this",
    "these",
    "those",
    "it",
    "its",
    "what",
    "which",
    "who",
    "whom",
    "whose",
    "when",
    "where",
    "why",
    "how",
    "much",
    "many",
    "does",
    "do",
    "did",
    "can",
    "could",
    "should",
    "would",
    "will",
    "shall",
    "may",
    "might",
    "must",
    "there",
    "their",
    "our",
    "your",
    "my",
    "me",
    "we",
    "you",
    "they",
    "i",
    "please",
    "tell",
    "about",
    "any",
    "all",
    "per",
    "under",
    "over",
    "than",
    "then",
    "into",
    "out",
}
MIN_COVERAGE = 0.6
TOP_K = 8


def _stem(w: str) -> str:
    """Crude, predictable stemming: drop a plural/tense suffix, then keep at most 5 characters of long words, so
    approve/approval/approved and verify/verified share a key."""
    for suf in ("ings", "ing", "ied", "ies", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            w = w[: -len(suf)] + ("y" if suf in ("ied", "ies") else "")
            break
    return w[:5] if len(w) > 5 and w.isalpha() else w


def _number(t: str) -> str | None:
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?|\d+(\.\d+)?", t):
        try:
            return format(Decimal(t.replace(",", "")).normalize(), "f")
        except InvalidOperation:
            return None
    return None


def terms(text: str) -> list[str]:
    raw = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-.,]*[A-Za-z0-9]|[A-Za-z0-9]", text)
    out = []
    for t in raw:
        t = t.strip(".,").lower()
        if t in STOP or len(t) < 2:
            continue
        num = _number(t)
        out.append(num if num is not None else _stem(t.replace(",", "")))
    return out


TABLE_ROW = re.compile(r"\S {2,}\S")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")


def _units(chunk_text: str) -> list[tuple[int, int, str]]:
    """Answer candidates with offsets into the chunk: table-like lines stand alone; prose lines are merged into
    paragraphs (newline -> space keeps offsets 1:1) and split into sentences."""
    out: list[tuple[int, int, str]] = []
    pos = 0
    para: list[tuple[int, int]] = []

    def flush() -> None:
        if not para:
            return
        s0, e0 = para[0][0], para[-1][1]
        flat = chunk_text[s0:e0].replace("\n", " ")
        cursor = 0
        for m in [*SENTENCE_END.finditer(flat), None]:
            end = m.start() if m else len(flat)
            seg = flat[cursor:end]
            if seg.strip():
                lead = len(seg) - len(seg.lstrip())
                out.append((s0 + cursor + lead, s0 + end, re.sub(r"\s+", " ", seg.strip())))
            if m:
                cursor = m.end()
        para.clear()

    for ln in chunk_text.split("\n"):
        start, end = pos, pos + len(ln)
        pos = end + 1
        stripped = ln.strip()
        if not stripped or re.fullmatch(r"[-=_*~.]{3,}", stripped):  # blank line or heading underline
            flush()
        elif TABLE_ROW.search(stripped) or (
            re.match(r"^(\d+(\.\d+)*\.?|[A-Z][A-Za-z ]{0,40}:)\s", stripped) and len(stripped) < 60
        ):
            flush()
            out.append((start + (len(ln) - len(ln.lstrip())), end, re.sub(r"\s{2,}", "  ", stripped)))
        else:
            para.append((start, end))
    flush()
    return out


def extractive_answer(question: str, hits: list[dict[str, Any]]) -> dict[str, Any]:
    q_terms = list(dict.fromkeys(terms(question)))
    if not q_terms or not hits:
        return {"status": "insufficient_evidence", "parts": [], "reason": "no_terms" if not q_terms else "no_hits"}
    docs_terms = [set(terms(h["text"])) for h in hits]
    n = len(hits)
    idf = {t: math.log(1 + n / (1 + sum(1 for d in docs_terms if t in d))) + 0.5 for t in q_terms}
    total_weight = sum(idf.values())
    best: list[tuple[float, int, dict[str, Any], tuple[int, int, str], list[str], float]] = []
    for rank, h in enumerate(hits):
        context = docs_terms[rank] | set(terms(h["title"]))
        for unit in _units(h["text"]):
            if text_is_instruction_like(unit[2]):
                continue
            u_terms = Counter(terms(unit[2]))
            matched = [t for t in q_terms if t in u_terms]
            if not matched:
                continue
            # Terms found only elsewhere in the same passage (e.g. the PO number in the header) count half.
            ctx_only = [t for t in q_terms if t not in u_terms and t in context]
            coverage = (sum(idf[t] for t in matched) + 0.5 * sum(idf[t] for t in ctx_only)) / total_weight
            novel = [t for t in u_terms if t not in q_terms]
            if not novel:
                continue  # a line that only repeats the question answers nothing
            score = coverage + 0.02 * (TOP_K - min(rank, TOP_K))
            best.append((score, rank, h, unit, matched, coverage))
    if not best:
        return {"status": "insufficient_evidence", "parts": [], "reason": "no_overlap"}
    best.sort(key=lambda x: -x[0])
    _score, _, h, unit, matched, coverage = best[0]
    needed = min(2, len(q_terms))
    if coverage < MIN_COVERAGE or len(matched) < needed:
        return {
            "status": "insufficient_evidence",
            "parts": [],
            "reason": "low_coverage",
            "best_coverage": round(coverage, 3),
        }
    parts = [{"text": unit[2], "citations": ["S1"]}]
    citations = [
        {"label": "S1", "hit": h, "quote": unit[2], "start": h["start"] + unit[0], "end": h["start"] + unit[1]}
    ]
    return {
        "status": "answered",
        "parts": parts,
        "citations": citations,
        "coverage": round(coverage, 3),
        "matched_terms": matched,
    }


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def ask(db: Session, workspace: Workspace, user: User, question: str, filters: SearchFilters | None = None) -> Answer:
    question = re.sub(r"\s+", " ", question).strip()[:500]
    started = time.monotonic()
    retrieval = search(db, workspace.id, question, filters, mode="hybrid", limit=TOP_K)
    hits = retrieval["results"]
    q = Question(
        workspace_id=workspace.id,
        user_id=user.id,
        text=question,
        filters={k: (str(v) if v is not None else None) for k, v in vars(filters or SearchFilters()).items()},
    )
    db.add(q)
    db.flush()
    outcome = extractive_answer(question, hits)
    text = (
        " ".join(p["text"] for p in outcome.get("parts", []))
        if outcome["status"] == "answered"
        else "Insufficient evidence in the searched documents to answer this question."
    )
    answer = Answer(
        question_id=q.id,
        workspace_id=workspace.id,
        status=outcome["status"],
        text=text,
        parts=outcome.get("parts", []),
        latency_ms=int((time.monotonic() - started) * 1000),
        retrieval={
            "hits": [
                {"chunk_id": h["chunk_id"], "document_id": h["document_id"], "page": h["page"], "score": h["score"]}
                for h in hits
            ],
            "reason": outcome.get("reason"),
            "coverage": outcome.get("coverage"),
            "embedding": get_settings().embeddings_label,
        },
    )
    db.add(answer)
    db.flush()
    for c in outcome.get("citations", []):
        h = c["hit"]
        chunk = db.get(Chunk, uuid.UUID(h["chunk_id"]))
        valid = chunk is not None and chunk.workspace_id == workspace.id and _norm(c["quote"]) in _norm(chunk.text)
        db.add(
            Citation(
                answer_id=answer.id,
                workspace_id=workspace.id,
                label=c["label"],
                chunk_id=chunk.id if chunk else None,
                document_id=uuid.UUID(h["document_id"]),
                page_no=h["page"],
                quote=c["quote"][:2000],
                start_offset=c.get("start"),
                end_offset=c.get("end"),
                valid=valid,
                invalid_reason=None if valid else "quote_not_in_chunk",
            )
        )
    db.flush()
    return answer
