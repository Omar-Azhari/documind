"""PDF parsing: text + word boxes (pdfplumber/pdfminer), rasterised pages (PDFium), optional OCR.

Safety notes:
* pypdfium2 is used without `init_forms()`, so form scripts and JavaScript are never initialised or run.
* Active content (OpenAction, JavaScript name trees, Launch actions, embedded files, XFA) is detected and
  reported as a flag; it is never executed and the original PDF is never rendered by the browser.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from app.domain.parsing.model import ParsedDocument, ParsedPage, ParseError

LINE_TOLERANCE = 2.5  # points: words whose tops differ by less than this share a line
WIDE_GAP = 12.0  # points: a horizontal gap wider than this is written as two spaces


def _active_content(reader: Any) -> list[str]:
    found: list[str] = []
    try:
        root = reader.trailer["/Root"]
        if "/OpenAction" in root:
            # A destination array (e.g. "open at page 1, fit width") is benign; only action dictionaries count.
            action = root["/OpenAction"].get_object()
            if hasattr(action, "get") and action.get("/S") in (
                "/JavaScript",
                "/Launch",
                "/URI",
                "/SubmitForm",
                "/ImportData",
            ):
                found.append("open_action")
        if "/AA" in root:
            found.append("additional_actions")
        names = root.get("/Names")
        if names is not None:
            names = names.get_object()
            if "/JavaScript" in names:
                found.append("javascript")
            if "/EmbeddedFiles" in names:
                found.append("embedded_files")
        acro = root.get("/AcroForm")
        if acro is not None and "/XFA" in acro.get_object():
            found.append("xfa_form")
        for page in reader.pages[:50]:
            for annot in page.get("/Annots") or []:
                a = annot.get_object().get("/A")
                if a is not None and a.get_object().get("/S") in ("/Launch", "/JavaScript"):
                    found.append("annotation_action")
                    break
    except Exception:  # noqa: S110 - detection is best effort; parsing continues
        pass
    return sorted(set(found))


def _layout_words(plumber_page: Any) -> tuple[str, list[dict[str, Any]]]:
    raw = plumber_page.extract_words(
        x_tolerance=1.5, y_tolerance=2.5, keep_blank_chars=False, use_text_flow=False, extra_attrs=["size"]
    )
    raw.sort(key=lambda w: (w["top"], w["x0"]))
    lines: list[list[dict[str, Any]]] = []
    tops: list[float] = []
    for w in raw:
        if lines and abs(w["top"] - tops[-1]) <= LINE_TOLERANCE:
            lines[-1].append(w)
        else:
            lines.append([w])
            tops.append(w["top"])
    parts: list[str] = []
    words: list[dict[str, Any]] = []
    pos = 0
    for li, line in enumerate(lines):
        line.sort(key=lambda w: w["x0"])
        if li:
            parts.append("\n")
            pos += 1
        prev_x1: float | None = None
        for w in line:
            if prev_x1 is not None:
                sep = "  " if w["x0"] - prev_x1 > WIDE_GAP else " "
                parts.append(sep)
                pos += len(sep)
            t = w["text"]
            words.append(
                {
                    "t": t,
                    "s": pos,
                    "e": pos + len(t),
                    "b": [round(w["x0"], 2), round(w["top"], 2), round(w["x1"], 2), round(w["bottom"], 2)],
                    "z": round(float(w.get("size") or 0), 1),
                }
            )
            parts.append(t)
            pos += len(t)
            prev_x1 = w["x1"]
    return "".join(parts), words


def _ocr_words(png: bytes, scale: float, timeout: int) -> tuple[str, list[dict[str, Any]]]:
    from app.adapters.ocr import get_ocr

    engine = get_ocr()
    ocr = engine.recognise(png, timeout)
    # Group OCR words into lines by vertical centre, then lay out like PDF text.
    ocr.sort(key=lambda w: (w.top + w.height / 2, w.left))
    lines: list[list[Any]] = []
    centres: list[float] = []
    for w in ocr:
        c = w.top + w.height / 2
        if lines and abs(c - centres[-1]) <= max(4.0, w.height * 0.5):
            lines[-1].append(w)
        else:
            lines.append([w])
            centres.append(c)
    parts: list[str] = []
    words: list[dict[str, Any]] = []
    pos = 0
    for li, line in enumerate(lines):
        line.sort(key=lambda w: w.left)
        if li:
            parts.append("\n")
            pos += 1
        for wi, w in enumerate(line):
            if wi:
                parts.append(" ")
                pos += 1
            words.append(
                {
                    "t": w.text,
                    "s": pos,
                    "e": pos + len(w.text),
                    "b": [
                        round(w.left / scale, 2),
                        round(w.top / scale, 2),
                        round((w.left + w.width) / scale, 2),
                        round((w.top + w.height) / scale, 2),
                    ],
                    "c": round(w.confidence, 1),
                }
            )
            parts.append(w.text)
            pos += len(w.text)
    return "".join(parts), words


def parse_pdf(path: str, max_pages: int, render_scale: float, ocr_timeout: int = 60) -> ParsedDocument:
    import pdfplumber
    import pypdfium2 as pdfium
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    from app.adapters.ocr import get_ocr

    data = Path(path).read_bytes()
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ParseError(
                "pdf_encrypted",
                "The PDF is password-protected or encrypted. Remove the protection and upload it again.",
            )
        page_count = len(reader.pages)
    except ParseError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ParseError(
            "pdf_corrupt", "The PDF structure is damaged and cannot be read. Re-export it from the source system."
        ) from exc
    if page_count == 0:
        raise ParseError("pdf_empty", "The PDF has no pages.")
    if page_count > max_pages:
        raise ParseError("too_many_pages", f"The PDF has {page_count} pages; the limit is {max_pages}.")

    info: dict[str, Any] = {"page_count": page_count, "active_content": _active_content(reader)}
    warnings: list[dict[str, Any]] = []
    if info["active_content"]:
        warnings.append(
            {
                "code": "active_content",
                "severity": "warning",
                "message": "The PDF contains active content ("
                + ", ".join(info["active_content"])
                + "). It was not executed; the viewer shows rasterised pages only.",
            }
        )
    ocr = get_ocr()
    pages: list[ParsedPage] = []
    try:
        pdf_doc = pdfium.PdfDocument(data)  # forms/JS are not initialised
        with pdfplumber.open(io.BytesIO(data)) as plumber:
            for i, ppage in enumerate(plumber.pages):
                text, words = _layout_words(ppage)
                fpage = pdf_doc[i]
                bitmap = fpage.render(scale=render_scale)
                pil = bitmap.to_pil().convert("RGB")
                buf = io.BytesIO()
                pil.save(buf, format="PNG", optimize=True)
                thumb = pil.copy()
                thumb.thumbnail((180, 240))
                tbuf = io.BytesIO()
                thumb.save(tbuf, format="PNG", optimize=True)
                source = "pdf_text"
                if len(words) < 3:
                    if ocr.available:
                        text, words = _ocr_words(buf.getvalue(), render_scale, ocr_timeout)
                        source = "ocr"
                    else:
                        source = "none"
                pages.append(
                    ParsedPage(
                        page_no=i + 1,
                        text=text,
                        words=words,
                        text_source=source,
                        width=float(ppage.width),
                        height=float(ppage.height),
                        image_png=buf.getvalue(),
                        thumb_png=tbuf.getvalue(),
                        image_width=pil.width,
                        image_height=pil.height,
                    )
                )
                fpage.close()
        pdf_doc.close()
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(
            "pdf_corrupt",
            "The PDF could not be rendered or its text could not be read. Re-export it from the source system.",
        ) from exc

    no_text = [p.page_no for p in pages if p.text_source == "none"]
    if no_text:
        warnings.append(
            {
                "code": "ocr_unavailable",
                "severity": "error",
                "message": f"Page(s) {', '.join(map(str, no_text))} contain no text layer and OCR is "
                "not available on this deployment. Fields on those pages need manual entry.",
                "pages": no_text,
            }
        )
    info["ocr_engine"] = ocr.name
    info["pages_without_text"] = no_text
    return ParsedDocument(pages, info, warnings)
