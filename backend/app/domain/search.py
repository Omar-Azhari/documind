"""Workspace-scoped retrieval: PostgreSQL full-text search, pgvector similarity, and a hybrid of the two.

Hybrid ranking is Reciprocal Rank Fusion (k = 60) over the lexical and vector candidate lists. RRF uses ranks,
not raw scores, so the two very different score scales never need calibrating against each other.
Every query filters on workspace_id in SQL (chunks and their documents), never only in the UI.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.adapters.embeddings import get_embedder

RRF_K = 60
CANDIDATES = 40
HL_START, HL_STOP = "\ue000", "\ue001"
HEADLINE_OPTS = (
    f'StartSel={HL_START}, StopSel={HL_STOP}, MaxFragments=2, MaxWords=30, MinWords=12, FragmentDelimiter=" … "'
)


@dataclass
class SearchFilters:
    doc_types: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    document_id: uuid.UUID | None = None


def _filter_sql(f: SearchFilters, params: dict[str, Any]) -> str:
    sql = ""
    if f.doc_types:
        sql += " and d.doc_type = any(:doc_types)"
        params["doc_types"] = f.doc_types
    if f.statuses:
        sql += " and d.status = any(:statuses)"
        params["statuses"] = f.statuses
    if f.date_from:
        sql += " and coalesce(d.document_date, d.created_at::date) >= :date_from"
        params["date_from"] = f.date_from
    if f.date_to:
        sql += " and coalesce(d.document_date, d.created_at::date) <= :date_to"
        params["date_to"] = f.date_to
    if f.document_id:
        sql += " and d.id = :document_id"
        params["document_id"] = f.document_id
    return sql


def _prefix_tsquery(q: str) -> str | None:
    terms = [t for t in re.findall(r"[A-Za-z0-9]+", q) if len(t) > 1][:12]
    return " | ".join(f"{t.lower()}:*" for t in terms) or None


def lexical(
    db: Session, workspace_id: uuid.UUID, q: str, f: SearchFilters, limit: int = CANDIDATES
) -> list[tuple[Any, float]]:
    params: dict[str, Any] = {"ws": workspace_id, "q": q, "limit": limit}
    where = _filter_sql(f, params)
    rows = db.execute(
        text(f"""
        select c.id, ts_rank_cd(c.tsv, websearch_to_tsquery('english', :q), 32) as score
          from chunks c join documents d on d.id = c.document_id
         where c.workspace_id = :ws and d.workspace_id = :ws
           and c.tsv @@ websearch_to_tsquery('english', :q) {where}
         order by score desc, c.title, c.page_no, c.chunk_index, c.id limit :limit"""),
        params,
    ).all()
    if rows:
        return [(r.id, float(r.score)) for r in rows]
    # Fallback for partial identifiers ("KST-44", "PO-2026-04"): prefix terms OR-ed together.
    prefix = _prefix_tsquery(q)
    if not prefix:
        return []
    params["pq"] = prefix
    rows = db.execute(
        text(f"""
        select c.id, ts_rank_cd(c.tsv, to_tsquery('simple', :pq), 32) as score
          from chunks c join documents d on d.id = c.document_id
         where c.workspace_id = :ws and d.workspace_id = :ws
           and c.tsv @@ to_tsquery('simple', :pq) {where}
         order by score desc, c.title, c.page_no, c.chunk_index, c.id limit :limit"""),
        params,
    ).all()
    return [(r.id, float(r.score)) for r in rows]


def vector(
    db: Session, workspace_id: uuid.UUID, q: str, f: SearchFilters, limit: int = CANDIDATES
) -> list[tuple[Any, float]]:
    embedder = get_embedder()
    if embedder is None:
        return []
    vec = embedder.embed([q])[0]
    params: dict[str, Any] = {
        "ws": workspace_id,
        "v": "[" + ",".join(f"{x:.6f}" for x in vec) + "]",
        "limit": limit,
        "model": embedder.name,
    }
    where = _filter_sql(f, params)
    rows = db.execute(
        text(f"""
        select c.id, 1 - (c.embedding <=> cast(:v as vector)) as score
          from chunks c join documents d on d.id = c.document_id
         where c.workspace_id = :ws and d.workspace_id = :ws and c.embedding is not null
           and c.embedding_model = :model {where}
         order by c.embedding <=> cast(:v as vector), c.title, c.page_no, c.chunk_index, c.id limit :limit"""),
        params,
    ).all()
    return [(r.id, float(r.score)) for r in rows if r.score > 0.05]


def fuse(lists: dict[str, list[tuple[Any, float]]]) -> list[tuple[Any, float, dict[str, Any]]]:
    scores: dict[Any, float] = {}
    parts: dict[Any, dict[str, Any]] = {}
    for name, ranked in lists.items():
        for rank, (cid, raw) in enumerate(ranked, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
            parts.setdefault(cid, {})[name] = {"rank": rank, "score": round(raw, 4)}
    # Ties fall back to the best single-list rank, then to first appearance. Both inputs are ordered
    # deterministically (score, then title/page/chunk), so the fused order is stable run to run;
    # breaking ties on the random chunk UUID made evaluation scores drift between runs.
    best = {cid: min(p["rank"] for p in parts[cid].values()) for cid in scores}
    ordered = sorted(scores.items(), key=lambda kv: (-round(kv[1], 9), best[kv[0]]))
    return [(cid, round(s, 5), parts[cid]) for cid, s in ordered]


def segments(snippet: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for part in re.split(f"({HL_START}.*?{HL_STOP})", snippet):
        if not part:
            continue
        if part.startswith(HL_START):
            out.append({"text": part[1:-1], "hl": True})
        else:
            out.append({"text": part, "hl": False})
    return out


def search(
    db: Session,
    workspace_id: uuid.UUID,
    q: str,
    f: SearchFilters | None = None,
    mode: str = "hybrid",
    limit: int = 10,
    offset: int = 0,
) -> dict[str, Any]:
    f = f or SearchFilters()
    q = q.strip()[:300]
    if not q:
        return {"query": q, "mode": mode, "results": [], "total_candidates": 0}
    lists: dict[str, list[tuple[Any, float]]] = {}
    if mode in ("hybrid", "lexical"):
        lists["lexical"] = lexical(db, workspace_id, q, f)
    if mode in ("hybrid", "vector"):
        lists["vector"] = vector(db, workspace_id, q, f)
    fused = fuse(lists)
    page = fused[offset : offset + limit]
    if not page:
        return {"query": q, "mode": mode, "results": [], "total_candidates": len(fused)}
    ids = [cid for cid, _, _ in page]
    rows = {
        r.id: r
        for r in db.execute(
            text("""
        select c.id, c.document_id, c.page_no, c.chunk_index, c.start_offset, c.end_offset, c.flags, c.text,
               d.title, d.doc_type, d.status, d.document_date,
               ts_headline('english', c.text, websearch_to_tsquery('english', :q), :opts) as headline
          from chunks c join documents d on d.id = c.document_id
         where c.id = any(:ids) and c.workspace_id = :ws and d.workspace_id = :ws"""),
            {"ids": ids, "ws": workspace_id, "q": q, "opts": HEADLINE_OPTS},
        ).all()
    }
    results = []
    for cid, score, parts in page:
        r = rows.get(cid)
        if r is None:
            continue
        results.append(
            {
                "chunk_id": str(r.id),
                "document_id": str(r.document_id),
                "title": r.title,
                "doc_type": r.doc_type,
                "status": r.status,
                "document_date": r.document_date.isoformat() if r.document_date else None,
                "page": r.page_no,
                "start": r.start_offset,
                "end": r.end_offset,
                "score": score,
                "signals": parts,
                "snippet": segments(r.headline),
                "flags": r.flags or [],
                "text": r.text,
            }
        )
    return {"query": q, "mode": mode, "results": results, "total_candidates": len(fused)}
