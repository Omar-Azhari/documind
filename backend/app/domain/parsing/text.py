from __future__ import annotations

import re

from app.domain.parsing.model import ParsedDocument, ParsedPage, ParseError, words_from_plain_text

LINES_PER_PAGE = 60
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise ParseError("text_binary", "The file contains binary data and is not a plain-text document.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("text_encoding", "Text files must be UTF-8 encoded.") from exc
    return text


def parse_text(data: bytes, max_chars: int) -> ParsedDocument:
    text = decode_text(data).replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > max_chars:
        raise ParseError("text_too_long", f"The text has {len(text):,} characters; the limit is {max_chars:,}.")
    # Form feeds split pages; otherwise fixed-size pages keep citations precise.
    raw_pages = text.split("\f") if "\f" in text else None
    if raw_pages is None:
        lines = text.split("\n")
        raw_pages = ["\n".join(lines[i : i + LINES_PER_PAGE]) for i in range(0, max(len(lines), 1), LINES_PER_PAGE)]
    pages: list[ParsedPage] = []
    for i, raw in enumerate(raw_pages):
        clean = _CONTROL.sub("", raw.replace("\t", "    ")).strip("\n")
        pages.append(ParsedPage(page_no=i + 1, text=clean, words=words_from_plain_text(clean), text_source="plain"))
    if not any(p.text.strip() for p in pages):
        raise ParseError("text_empty", "The text file is empty.")
    return ParsedDocument(pages, {"page_count": len(pages), "active_content": []}, [])
