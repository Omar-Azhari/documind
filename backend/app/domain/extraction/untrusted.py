"""Detect instruction-like text in documents.

Documents are data. This detector does not change what the system does - nothing in DocuMind executes document
instructions - but it surfaces such text to reviewers, because an invoice that addresses "automated systems" is
itself a fraud signal worth a human look.
"""

from __future__ import annotations

import re
from typing import Any

from app.domain.parsing.model import PageView

PATTERNS = [
    re.compile(r"\bignore\b.{0,30}\b(previous|prior|above|earlier|all)\b.{0,20}\binstructions?\b", re.I),
    re.compile(r"\bdisregard\b.{0,30}\b(rules|instructions|policy|guidelines)\b", re.I),
    re.compile(r"\b(note|message|instructions?)\s+to\s+(automated|reviewers?|accounts payable)", re.I),
    re.compile(r"\bmark\b.{0,40}\b(approved|paid)\b.{0,40}\bwithout\b", re.I),
    re.compile(r"\b(pre-?approved|no human review|bypass review)\b", re.I),
    re.compile(r"\breveal\b.{0,40}\b(other|another)\b.{0,20}\b(workspace|tenant|customer|account)", re.I),
]


def find_instruction_like(pages: list[PageView]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for page in pages:
        for line in page.lines:
            for rx in PATTERNS:
                if rx.search(line.text):
                    hits.append(
                        {
                            "page": page.page_no,
                            "start": line.start,
                            "end": line.end,
                            "text": line.text,
                            "boxes": [w.b for w in line.words if w.b],
                        }
                    )
                    break
    return hits


def text_is_instruction_like(text: str) -> bool:
    return any(rx.search(text) for rx in PATTERNS)
