from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ParseError(Exception):
    """A parse failure with a stable code. Non-retryable codes describe the file, not the system."""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class ParsedPage:
    page_no: int
    text: str
    words: list[dict[str, Any]]
    text_source: str  # pdf_text | ocr | plain | none
    width: float | None = None
    height: float | None = None
    image_png: bytes | None = None
    thumb_png: bytes | None = None
    image_width: int | None = None
    image_height: int | None = None


@dataclass
class ParsedDocument:
    pages: list[ParsedPage]
    info: dict[str, Any] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Word:
    t: str
    s: int
    e: int
    b: list[float] | None = None
    z: float | None = None

    @property
    def x0(self) -> float:
        return self.b[0] if self.b else 0.0

    @property
    def x1(self) -> float:
        return self.b[2] if self.b else 0.0

    @property
    def xc(self) -> float:
        return (self.b[0] + self.b[2]) / 2 if self.b else 0.0


@dataclass
class Line:
    page_no: int
    index: int
    text: str
    start: int
    end: int
    words: list[Word]

    @property
    def has_boxes(self) -> bool:
        return bool(self.words) and all(w.b for w in self.words)

    @property
    def top(self) -> float:
        return min((w.b[1] for w in self.words if w.b), default=0.0)

    @property
    def max_size(self) -> float:
        return max((w.z or 0.0 for w in self.words), default=0.0)


@dataclass
class PageView:
    page_no: int
    text: str
    lines: list[Line]
    text_source: str
    width: float | None = None
    height: float | None = None


def build_page_view(
    page_no: int,
    text: str,
    words: list[dict[str, Any]],
    text_source: str,
    width: float | None = None,
    height: float | None = None,
) -> PageView:
    """Rebuild lines (with their words and boxes) from the stored page text + word list."""
    ws = [Word(w["t"], w["s"], w["e"], w.get("b"), w.get("z")) for w in words]
    lines: list[Line] = []
    pos = 0
    wi = 0
    for idx, raw in enumerate(text.split("\n")):
        start, end = pos, pos + len(raw)
        line_words: list[Word] = []
        while wi < len(ws) and ws[wi].s < end + 1:
            if ws[wi].s >= start:
                line_words.append(ws[wi])
            wi += 1
        lines.append(Line(page_no, idx, raw, start, end, line_words))
        pos = end + 1
    return PageView(page_no, text, lines, text_source, width, height)


def words_from_plain_text(text: str) -> list[dict[str, Any]]:
    import re

    return [{"t": m.group(0), "s": m.start(), "e": m.end()} for m in re.finditer(r"\S+", text)]
