"""Shared extraction types and the documented confidence heuristic.

Confidence is NOT a calibrated probability. It is a score built from named signals so a reviewer can see why a
field was marked low. Each field stores the signals in `confidence_basis`:

    base by method   label_inline 0.90 | label_below 0.85 | table_row 0.85 | label_alt 0.70 |
                     header_font 0.65 | first_line 0.55
    caps/penalties   ambiguous_date cap 0.55 | symbol_currency_ambiguous cap 0.65 |
                     conflicting_candidates x0.5 | ocr_text -0.15 | pattern_mismatch -0.25

The score describes how the value was read, not whether it is valid: validation problems (sum checks, missing
fields, date order) are reported as separate issues on the field and block approval on their own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.domain.parsing.model import Line, PageView, Word

BASE_CONFIDENCE = {
    "label_inline": 0.90,
    "label_below": 0.85,
    "table_row": 0.85,
    "label_alt": 0.70,
    "header_font": 0.65,
    "first_line": 0.55,
    "explicit_code": 0.92,
    "currency_statement": 0.90,
    "code_near_amount": 0.85,
    "symbol": 0.80,
}


@dataclass
class Cell:
    text: str
    start: int  # offset in page text
    end: int
    words: list[Word]
    col: int  # character column within the line (used when no coordinates exist)

    @property
    def x0(self) -> float:
        return self.words[0].x0 if self.words and self.words[0].b else float(self.col) * 6.0

    @property
    def x1(self) -> float:
        return self.words[-1].x1 if self.words and self.words[-1].b else float(self.col + len(self.text)) * 6.0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


def cells(line: Line) -> list[Cell]:
    """Split a line into cells: runs of words separated by single spaces. Wide gaps split cells."""
    out: list[Cell] = []
    for m in re.finditer(r"\S+(?: \S+)*", line.text):
        s, e = line.start + m.start(), line.start + m.end()
        ws = [w for w in line.words if w.s >= s and w.e <= e]
        out.append(Cell(m.group(0), s, e, ws, m.start()))
    return out


@dataclass
class Candidate:
    key: str
    raw_text: str
    value: Any
    page: PageView
    start: int
    end: int
    words: list[Word]
    method: str
    priority: int = 0
    signals: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    line_text: str = ""

    def evidence(self) -> dict[str, Any]:
        boxes = [w.b for w in self.words if w.b]
        return {
            "page": self.page.page_no,
            "start": self.start,
            "end": self.end,
            "text": self.raw_text,
            "line": self.line_text,
            "boxes": boxes,
            "coordinate_source": self.page.text_source if boxes else "none",
        }


@dataclass
class FieldResult:
    key: str
    label: str
    value_type: str
    required: bool
    position: int
    value: Any = None
    raw_text: str | None = None
    confidence: float | None = None
    basis: list[dict[str, Any]] = field(default_factory=list)
    evidence: dict[str, Any] | None = None
    alternatives: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ExtractionOutput:
    fields: list[FieldResult]
    document_issues: list[dict[str, Any]]
    signals: dict[str, Any]
    provider: str
    provider_version: str


def score(method: str, page: PageView, extra: list[dict[str, Any]] | None = None) -> tuple[float, list[dict[str, Any]]]:
    base = BASE_CONFIDENCE.get(method, 0.6)
    basis: list[dict[str, Any]] = [{"signal": method, "effect": f"base {base:.2f}"}]
    conf = base
    if page.text_source == "ocr":
        conf -= 0.15
        basis.append({"signal": "ocr_text", "effect": "-0.15"})
    for sig in extra or []:
        if "cap" in sig:
            conf = min(conf, sig["cap"])
            basis.append({"signal": sig["signal"], "effect": f"cap {sig['cap']:.2f}"})
        elif "mult" in sig:
            conf *= sig["mult"]
            basis.append({"signal": sig["signal"], "effect": f"x{sig['mult']}"})
        elif "delta" in sig:
            conf += sig["delta"]
            basis.append({"signal": sig["signal"], "effect": f"{sig['delta']:+.2f}"})
    return round(max(0.0, min(1.0, conf)), 3), basis


def issue(code: str, severity: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "severity": severity, "message": message, **({"details": details} if details else {})}
