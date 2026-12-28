"""Deterministic document classification by weighted keyword evidence.

Output confidence is the winning share of total evidence (margin-based), labelled uncalibrated in the UI.
Below 0.6, or with too little evidence, the type is `unknown` and the document goes to review.
"""

from __future__ import annotations

import re
from typing import Any

from app.domain.parsing.model import PageView

RULES: dict[str, list[tuple[str, float]]] = {
    "invoice": [
        (r"\binvoice\b", 3),
        (r"\btax invoice\b", 2),
        (r"\bbill(ed)? to\b", 2),
        (r"\bamount due\b", 2),
        (r"\btotal due\b", 2),
        (r"\binvoice (no|number|date)\b", 3),
        (r"\bdue date\b", 1),
        (r"\bremittance\b", 1),
        (r"\bpayment terms\b", 1),
    ],
    "purchase_order": [
        (r"\bpurchase order\b", 4),
        (r"\bpo number\b", 3),
        (r"\bship to\b", 2),
        (r"\bvendor\b", 2),
        (r"\border total\b", 2),
        (r"\bdelivery date\b", 1),
        (r"\brequested by\b", 1),
        (r"\bauthori[sz]ed signature\b", 1),
    ],
    "policy": [
        (r"\bpolicy\b", 3),
        (r"\bprocedure\b", 3),
        (r"\bthis (policy|procedure)\b", 4),
        (r"\bpurpose\b", 1),
        (r"\bscope\b", 1),
        (r"\boverview\b", 1),
        (r"\bmust\b", 0.5),
        (r"\beffective\b", 1),
        (r"\bowner\b", 0.5),
        (r"\bemployees?\b", 0.5),
        (r"\bapproval thresholds?\b", 1),
    ],
}


def classify(pages: list[PageView]) -> dict[str, Any]:
    text = "\n".join(p.text for p in pages[:3]).lower()
    first = pages[0].text[:600].lower() if pages else ""
    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for doc_type, rules in RULES.items():
        total = 0.0
        hits: list[str] = []
        for pattern, weight in rules:
            n = len(re.findall(pattern, text))
            if n:
                # Title-area hits count double; repeated hits saturate quickly.
                bonus = 2.0 if re.search(pattern, first) else 1.0
                total += weight * min(n, 3) ** 0.5 * bonus
                hits.append(pattern.strip("\\b"))
        scores[doc_type] = round(total, 2)
        evidence[doc_type] = hits
    # Transactional documents are tables of amounts; prose documents are not. Lines ending in an amount are a
    # structural signal that keyword counts alone miss (a policy *about* invoices says "invoice" a lot).
    amount_lines = len(re.findall(r"\d[\d,.]*\d{2}(?:\s?[A-Z]{3})?\s*$", text, re.M))
    for doc_type in ("invoice", "purchase_order"):
        scores[doc_type] = round(scores[doc_type] * (1.0 if amount_lines >= 2 else 0.35), 2)
    if amount_lines >= 2:
        scores["policy"] = round(scores["policy"] * 0.5, 2)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
    total_score = sum(scores.values()) or 1.0
    confidence = round(best_score / total_score, 3) if best_score else 0.0
    doc_type = best if best_score >= 4 and confidence >= 0.6 else "unknown"
    return {
        "doc_type": doc_type,
        "confidence": confidence,
        "scores": scores,
        "margin": round(best_score - runner_up, 2),
        "evidence": evidence[best][:6],
        "amount_lines": amount_lines,
        "method": "keyword-rules-v2",
    }
