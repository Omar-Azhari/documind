"""Deterministic invoice / purchase-order extraction over word coordinates.

Strategy (see docs/adr/0003-deterministic-first-extraction.md):
1. Lines are split into *cells* (runs of words separated by single spaces; wide gaps split cells).
2. A label regex must match at the start of a cell. Its value is the rest of the cell, else the next cell on
   the same line, else the cell directly below it (matched by x position - this handles stacked headers).
3. Amount fields take the right-most amount; subtotal/tax are only accepted below the line-item table header.
4. Line items: a header row with description + quantity + amount columns defines column centres; rows are
   assigned cell-by-cell to the nearest column until a totals label or the end of the page.
5. Every candidate is kept. Different values for the same field become `alternatives` plus a
   `conflicting_values` issue - the extractor never silently picks one of two disagreeing numbers.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.dates import parse_date
from app.domain.extraction.base import (
    Candidate,
    Cell,
    ExtractionOutput,
    FieldResult,
    cells,
    issue,
    score,
)
from app.domain.extraction.untrusted import find_instruction_like
from app.domain.money import CURRENCY_EXPONENT, find_amounts, is_exact, money_value
from app.domain.parsing.model import Line, PageView, Word
from app.domain.templates import FieldDef, TemplateSchema

VERSION = "rules-2026.12"

LABELS: dict[str, list[tuple[str, int]]] = {
    "invoice_number": [
        (r"invoice\s*(?:no\.?|number|num\.?|#)", 0),
        (r"inv\.?\s*(?:no\.?|#)", 1),
        (r"bill\s*(?:no\.?|number)", 2),
    ],
    "invoice_date": [(r"invoice\s*date", 0), (r"issue\s*date|date\s*of\s*issue|issued\s*on", 0), (r"date", 3)],
    "due_date": [(r"due\s*date|payment\s*due|due\s*by|pay\s*by", 0), (r"due(?:\s*on)?", 1)],
    "po_reference": [
        (r"po\s*(?:reference|ref\.?)|customer\s*po|purchase\s*order\s*(?:ref\.?|reference)", 0),
        (r"your\s*order\s*(?:no\.?|number)", 1),
    ],
    "po_number": [(r"po\s*(?:number|no\.?|#)|p\.o\.\s*(?:no\.?|#|number)|purchase\s*order\s*(?:no\.?|number|#)", 0)],
    "order_date": [(r"order\s*date|po\s*date|date\s*ordered", 0), (r"date", 3)],
    "delivery_date": [(r"delivery\s*date|required\s*by|deliver\s*by|delivery\s*required", 0)],
    "subtotal": [(r"sub-?\s*total|net\s*amount|total\s*before\s*tax|net\s*total", 0)],
    "tax": [(r"vat(?:\s*\(\d+(?:\.\d+)?%\))?|sales\s*tax|tax|gst|hst|mwst\.?|ust\.?", 0)],
    "total": [
        (r"total\s*due|amount\s*due|grand\s*total|invoice\s*total|order\s*total|total\s*amount", 0),
        (r"balance\s*due", 1),
        (r"total", 2),
    ],
    "payment_terms": [(r"payment\s*terms|terms\s*of\s*payment", 0), (r"terms", 1)],
    "vendor_name": [(r"vendor|supplier|sold\s*by", 0)],
}
TITLE_WORDS = re.compile(r"^(tax\s+)?(invoice|purchase\s+order|statement|credit\s+note|receipt)$", re.I)
ANY_LABEL = re.compile(
    r"^(?:"
    + "|".join(p for pats in LABELS.values() for p, _ in pats if p != "date")
    + r"|bill\s*to|ship\s*to|billed\s*to|currency|description|qty|quantity)\s*[:#.]?$",
    re.I,
)
RULE_LINE = re.compile(r"^[\s\-=_.*~+|]{3,}$")
STOP_ROW = re.compile(
    r"^(sub-?\s*total|net\s*amount|total|vat|tax|sales\s*tax|gst|mwst|amount\s*due|"
    r"order\s*total|balance|continued|page\s+\d+)",
    re.I,
)
HEADER_ROLES: dict[str, re.Pattern[str]] = {
    "sku": re.compile(r"^(sku|item\s*code|code|part\s*(no\.?|number))$", re.I),
    "description": re.compile(r"^(description|item|items|service|details|product)$", re.I),
    "quantity": re.compile(r"^(qty|quantity|units|hrs|hours)$", re.I),
    "unit_price": re.compile(r"^(unit\s*price|rate|price|unit\s*cost)$", re.I),
    "amount": re.compile(r"^(amount|line\s*total|total|ext\.?\s*price|net)$", re.I),
}
NUMERIC_ROLES = ("quantity", "unit_price", "amount")
CURRENCY_STATEMENT = re.compile(r"\b(?:amounts?|prices?|figures?)\s+(?:are\s+)?in\s+([A-Z]{3})\b")
CURRENCY_LABEL = re.compile(r"^currency\s*[:#]?\s*([A-Z]{3})?$", re.I)
CODE_NEAR_AMOUNT = re.compile(r"\d[\d,.']*\s*([A-Z]{3})\b|\b([A-Z]{3})\s*\d")


class _Ctx:
    def __init__(self, pages: list[PageView], date_order: str) -> None:
        self.pages = pages
        self.date_order = date_order
        self.table_start: dict[int, int] = {}  # page_no -> line index of first table header


def _label_regex(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"^(?:{pattern})(?![a-z])\s*[:#.]?\s*(?P<rest>.*)$", re.I)


def _is_label(text: str) -> bool:
    return bool(ANY_LABEL.match(text.strip())) or text.strip().endswith(":")


def _sub_cell(cell: Cell, offset: int) -> Cell:
    text = cell.text[offset:]
    start = cell.start + offset
    return Cell(text, start, cell.end, [w for w in cell.words if w.s >= start], cell.col + offset)


def _below(page: PageView, line: Line, label: Cell) -> Cell | None:
    for nxt in page.lines[line.index + 1 : line.index + 3]:
        options = [c for c in cells(nxt) if not _is_label(c.text)]
        if not options:
            continue
        has_boxes = nxt.has_boxes and line.has_boxes
        best = min(options, key=lambda c: abs(c.x0 - label.x0) if has_boxes else abs(c.col - label.col))
        dist = abs(best.x0 - label.x0) if has_boxes else abs(best.col - label.col) * 6
        if dist <= 36:
            return best
        return None
    return None


def labelled_values(
    ctx: _Ctx, key: str, patterns: list[tuple[str, int]]
) -> list[tuple[PageView, Line, Cell, str, int]]:
    """Yield (page, line, value_cell, method, priority) for every label occurrence."""
    out: list[tuple[PageView, Line, Cell, str, int]] = []
    compiled = [(_label_regex(p), prio) for p, prio in patterns]
    for page in ctx.pages:
        for line in page.lines:
            cs = cells(line)
            for ci, cell in enumerate(cs):
                for rx, prio in compiled:
                    m = rx.match(cell.text)
                    if not m:
                        continue
                    rest = m.group("rest")
                    method = "label_inline" if prio < 2 else "label_alt"
                    if rest.strip() and not _is_label(rest):
                        out.append((page, line, _sub_cell(cell, m.start("rest")), method, prio))
                    elif ci + 1 < len(cs) and not _is_label(cs[ci + 1].text):
                        out.append((page, line, cs[ci + 1], method, prio))
                    else:
                        below = _below(page, line, cell)
                        if below:
                            out.append((page, line, below, "label_below" if prio < 2 else "label_alt", prio))
                    break
    return out


def _candidate(
    key: str,
    page: PageView,
    line: Line,
    cell: Cell,
    value: Any,
    raw: str,
    method: str,
    prio: int,
    signals: list[dict[str, Any]] | None = None,
    issues: list[dict[str, Any]] | None = None,
    start: int | None = None,
    end: int | None = None,
) -> Candidate:
    s = cell.start if start is None else start
    e = cell.end if end is None else end
    words = [w for w in cell.words if w.s >= s and w.e <= e] or cell.words
    return Candidate(key, raw, value, page, s, e, words, method, prio, signals or [], issues or [], line.text)


# ------------------------------------------------------------------ typed value parsers


def _identifier(cell: Cell) -> tuple[str, int, int] | None:
    m = re.search(r"[A-Za-z0-9][A-Za-z0-9\-/.]*[A-Za-z0-9]", cell.text)
    if not m or not re.search(r"\d", m.group(0)):
        return None
    return m.group(0).upper(), cell.start + m.start(), cell.start + m.end()


def extract_identifier(ctx: _Ctx, key: str, patterns: list[tuple[str, int]]) -> list[Candidate]:
    out = []
    for page, line, cell, method, prio in labelled_values(ctx, key, patterns):
        ident = _identifier(cell)
        if ident:
            value, s, e = ident
            out.append(_candidate(key, page, line, cell, value, value, method, prio, start=s, end=e))
    return out


def extract_string(ctx: _Ctx, key: str, patterns: list[tuple[str, int]]) -> list[Candidate]:
    out = []
    for page, line, cell, method, prio in labelled_values(ctx, key, patterns):
        text = cell.text.strip()
        if text:
            out.append(_candidate(key, page, line, cell, text, cell.text, method, prio))
    return out


def extract_date(ctx: _Ctx, key: str, patterns: list[tuple[str, int]]) -> list[Candidate]:
    out = []
    for page, line, cell, method, prio in labelled_values(ctx, key, patterns):
        parsed = parse_date(cell.text, ctx.date_order)
        if not parsed or not parsed.value:
            continue
        signals: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        if parsed.ambiguous:
            signals.append({"signal": "ambiguous_date", "cap": 0.55})
            issues.append(
                issue(
                    "ambiguous_date",
                    "warning",
                    f"'{parsed.raw}' could be {parsed.value.isoformat()} or {parsed.alternatives[0]}. "
                    f"Read as {ctx.date_order}; confirm against the supplier's locale.",
                    alternatives=parsed.alternatives,
                    order=ctx.date_order,
                )
            )
        if parsed.two_digit_year:
            signals.append({"signal": "two_digit_year", "delta": -0.1})
        idx = cell.text.find(parsed.raw)
        s = cell.start + max(idx, 0)
        out.append(
            _candidate(
                key,
                page,
                line,
                cell,
                parsed.value.isoformat(),
                parsed.raw,
                method,
                prio,
                signals,
                issues,
                start=s,
                end=s + len(parsed.raw),
            )
        )
    return out


def _after_table(ctx: _Ctx, page: PageView, line: Line) -> bool:
    start = ctx.table_start.get(page.page_no)
    if start is None:
        # No table on this page: accept only if no table exists anywhere (e.g. text-only totals block).
        return not ctx.table_start or page.page_no > max(ctx.table_start)
    return line.index > start


def extract_money(
    ctx: _Ctx, key: str, patterns: list[tuple[str, int]], currency: str | None, below_table_only: bool
) -> list[Candidate]:
    out = []
    for page, line, cell, method, prio in labelled_values(ctx, key, patterns):
        if below_table_only and ctx.table_start and not _after_table(ctx, page, line):
            continue
        # The amount is the right-most amount on the line at or after the value cell.
        line_cells = [c for c in cells(line) if c.start >= cell.start]
        found = None
        for c in reversed(line_cells):
            amounts = find_amounts(c.text)
            if amounts:
                found = (c, amounts[-1])
                break
        if not found:
            continue
        c, amt = found
        cur = amt.code_currency or currency or amt.symbol_currency
        if not cur:
            continue
        signals: list[dict[str, Any]] = []
        issues: list[dict[str, Any]] = []
        if not is_exact(amt.amount, cur):
            issues.append(
                issue("amount_precision", "warning", f"{amt.raw} has more decimals than {cur} allows; rounded half-up.")
            )
        if prio > 0 and key == "total" and not _after_table(ctx, page, line):
            signals.append({"signal": "summary_box_total", "delta": -0.1})
        idx = c.text.rfind(amt.raw)
        s = c.start + max(idx, 0)
        effective_prio = prio + (1 if key == "total" and ctx.table_start and not _after_table(ctx, page, line) else 0)
        out.append(
            _candidate(
                key,
                page,
                line,
                c,
                money_value(amt.amount, cur),
                amt.raw,
                method,
                effective_prio,
                signals,
                issues,
                start=s,
                end=s + len(amt.raw),
            )
        )
    return out


def extract_header_name(ctx: _Ctx, key: str) -> list[Candidate]:
    """Issuer name = the largest-font line in the top third of page 1 that is not a document title."""
    if not ctx.pages:
        return []
    page = ctx.pages[0]
    if page.lines and page.lines[0].has_boxes and page.height:
        options = [
            ln
            for ln in page.lines
            if ln.has_boxes and ln.top < page.height * 0.33 and re.search(r"[A-Za-z]{3}", ln.text)
        ]
        best: tuple[Line, Cell] | None = None
        best_size = 0.0
        for ln in options:
            for c in cells(ln):
                size = max((w.z or 0) for w in c.words) if c.words else 0
                if TITLE_WORDS.match(c.text.strip()) or _is_label(c.text):
                    continue
                if size > best_size:
                    best, best_size = (ln, c), size
        if best:
            ln, c = best
            return [_candidate(key, page, ln, c, c.text.strip(), c.text, "header_font", 1)]
        return []
    for ln in page.lines:  # plain text: first non-title line
        t = ln.text.strip()
        if t and not TITLE_WORDS.match(t):
            c = cells(ln)[0]
            return [_candidate(key, page, ln, c, c.text.strip(), c.text, "first_line", 2)]
    return []


def extract_currency(ctx: _Ctx) -> list[Candidate]:
    out: list[Candidate] = []
    for page in ctx.pages:
        for line in page.lines:
            for c in cells(line):
                m = CURRENCY_LABEL.match(c.text)
                if m:
                    code = m.group(1)
                    target = c
                    if not code:
                        nxt = [x for x in cells(line) if x.start > c.start]
                        if nxt and re.fullmatch(r"[A-Z]{3}", nxt[0].text):
                            code, target = nxt[0].text, nxt[0]
                    if code in CURRENCY_EXPONENT:
                        i = target.text.rfind(code)
                        out.append(
                            _candidate(
                                "currency",
                                page,
                                line,
                                target,
                                code,
                                code,
                                "explicit_code",
                                0,
                                start=target.start + i,
                                end=target.start + i + 3,
                            )
                        )
            if m2 := CURRENCY_STATEMENT.search(line.text):
                code = m2.group(1)
                if code in CURRENCY_EXPONENT:
                    s = line.start + m2.start(1)
                    cell = Cell(code, s, s + 3, [w for w in line.words if w.s <= s < w.e + 1], 0)
                    out.append(_candidate("currency", page, line, cell, code, code, "currency_statement", 0))
    if out:
        return out
    # Fall back to codes or symbols printed with amounts.
    for page in ctx.pages:
        for line in page.lines:
            for c in cells(line):
                for amt in find_amounts(c.text):
                    if amt.code_currency:
                        i = c.text.rfind(amt.code_currency)
                        out.append(
                            _candidate(
                                "currency",
                                page,
                                line,
                                c,
                                amt.code_currency,
                                amt.code_currency,
                                "code_near_amount",
                                1,
                                start=c.start + i,
                                end=c.start + i + 3,
                            )
                        )
                    elif amt.symbol_currency:
                        sig = [{"signal": "symbol_currency_ambiguous", "cap": 0.65}] if amt.symbol_ambiguous else []
                        iss = (
                            [
                                issue(
                                    "currency_symbol_ambiguous",
                                    "warning",
                                    f"Only the symbol '{amt.raw[:1]}' is printed; {amt.symbol_currency} assumed.",
                                )
                            ]
                            if amt.symbol_ambiguous
                            else []
                        )
                        out.append(
                            _candidate("currency", page, line, c, amt.symbol_currency, amt.raw, "symbol", 2, sig, iss)
                        )
    return out


# ------------------------------------------------------------------ line items


def _header_roles(line: Line) -> dict[str, Cell] | None:
    roles: dict[str, Cell] = {}
    for c in cells(line):
        for role, rx in HEADER_ROLES.items():
            if role not in roles and rx.match(c.text.strip()):
                roles[role] = c
                break
    if {"description", "amount"} <= roles.keys() and ("quantity" in roles or "unit_price" in roles):
        return roles
    return None


def _decimal(text: str) -> Decimal | None:
    from app.domain.money import MoneyParseError, parse_decimal

    try:
        return parse_decimal(re.sub(r"[^\d,.'\-]", "", text))
    except (MoneyParseError, InvalidOperation):
        return None


def extract_line_items(
    ctx: _Ctx, currency: str | None, with_sku: bool
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], float]:
    rows: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    for page in ctx.pages:
        roles: dict[str, Cell] | None = None
        for line in page.lines:
            if roles is None:
                roles = _header_roles(line)
                if roles is not None:
                    ctx.table_start.setdefault(page.page_no, line.index)
                continue
            text = line.text.strip()
            if not text or RULE_LINE.match(text):  # blank or a drawn rule (----, ====, ____)
                continue
            if STOP_ROW.match(text):
                roles = None if not _header_roles(line) else roles
                if roles is None:
                    break
                continue
            row_cells = cells(line)
            numeric = [c for c in row_cells if re.fullmatch(r"[$€£¥]?\(?-?[\d.,']+\)?(?:\s?[A-Z]{3})?", c.text)]
            textual = [c for c in row_cells if c not in numeric]
            if not numeric or not textual:
                if textual and rows and not numeric and rows[-1]["_page"] == page.page_no:
                    rows[-1]["description"] += " " + " ".join(c.text for c in textual)  # wrapped description
                continue
            assigned: dict[str, Cell] = {}
            for c in numeric:
                role = min(
                    (r for r in NUMERIC_ROLES if r in roles),
                    key=lambda r: (
                        abs(roles[r].xc - c.xc)
                        if line.has_boxes
                        else abs((roles[r].col + len(roles[r].text)) - (c.col + len(c.text)))
                    ),
                )
                assigned.setdefault(role, c)
            if "amount" not in assigned:
                continue
            sku = None
            desc_cells = textual
            if with_sku and "sku" in roles and textual:
                first = textual[0]
                if re.fullmatch(r"[A-Z0-9][A-Z0-9\-]{3,}", first.text):
                    sku = first.text
                    desc_cells = textual[1:]
            cur = currency or "USD"
            amount = find_amounts(assigned["amount"].text)
            if not amount:
                continue
            row: dict[str, Any] = {
                "description": " ".join(c.text for c in desc_cells).strip(),
                "amount": money_value(amount[-1].amount, cur),
            }
            if with_sku:
                row["sku"] = sku
            if "quantity" in assigned:
                q = _decimal(assigned["quantity"].text)
                row["quantity"] = format(q.normalize(), "f") if q is not None else None
            if "unit_price" in assigned:
                up = find_amounts(assigned["unit_price"].text)
                row["unit_price"] = money_value(up[-1].amount, cur) if up else None
            row["_page"] = page.page_no
            rows.append(row)
            evidence_rows.append(
                {
                    "page": page.page_no,
                    "start": line.start,
                    "end": line.end,
                    "text": line.text,
                    "boxes": [w.b for w in line.words if w.b],
                }
            )
    for r in rows:
        r.pop("_page", None)
    conf = 0.85 if rows else 0.0
    if ctx.pages and ctx.pages[0].text_source == "ocr":
        conf -= 0.15
    return rows, evidence_rows, conf


# ------------------------------------------------------------------ orchestration


def _choose(key: str, cands: list[Candidate]) -> tuple[Candidate | None, list[Candidate], list[dict[str, Any]]]:
    if not cands:
        return None, [], []
    method_rank = {
        "label_inline": 0,
        "explicit_code": 0,
        "currency_statement": 0,
        "label_below": 1,
        "code_near_amount": 1,
        "header_font": 2,
        "label_alt": 3,
        "symbol": 3,
        "first_line": 4,
    }
    ordered = sorted(cands, key=lambda c: (c.priority, method_rank.get(c.method, 5), c.page.page_no, c.start))
    best = ordered[0]
    seen = {_norm(best.value)}
    alternatives: list[Candidate] = []
    # Totals compare across a wider label window: a page-1 "balance due" box that disagrees with the final
    # "total due" is exactly the conflict a reviewer must see.
    window = 2 if key == "total" else 1
    for c in ordered[1:]:
        n = _norm(c.value)
        if n not in seen and c.priority <= best.priority + window:
            alternatives.append(c)
            seen.add(n)
    issues: list[dict[str, Any]] = []
    if alternatives:
        listing = "; ".join(f"'{a.raw_text}' on page {a.page.page_no}" for a in alternatives)
        issues.append(
            issue(
                "conflicting_values",
                "error",
                f"The document states different values: '{best.raw_text}' on page {best.page.page_no} and {listing}.",
                values=[_display(best.value)] + [_display(a.value) for a in alternatives],
            )
        )
    return best, alternatives, issues


def _norm(v: Any) -> str:
    if isinstance(v, dict) and "minor" in v:
        return f"{v['minor']}:{v['currency']}"
    return str(v).strip().lower()


def _display(v: Any) -> str:
    if isinstance(v, dict) and "amount" in v:
        return f"{v['amount']} {v['currency']}"
    return str(v)


def _patterns_for(fd: FieldDef) -> list[tuple[str, int]]:
    pats = list(LABELS.get(fd.key, []))
    pats += [(re.escape(a), 1) for a in fd.aliases]
    if not pats:
        pats = [(re.escape(fd.label), 1)]
    return pats


# Locale hint for ambiguous numeric dates when the template defers to the workspace. The hint never removes the
# ambiguity warning; it only decides which reading is shown first.
CURRENCY_DATE_ORDER = {
    "USD": "MDY",
    "GBP": "DMY",
    "EUR": "DMY",
    "AUD": "DMY",
    "NZD": "DMY",
    "INR": "DMY",
    "ZAR": "DMY",
    "CHF": "DMY",
    "SEK": "DMY",
    "NOK": "DMY",
    "DKK": "DMY",
}


def extract(pages: list[PageView], schema: TemplateSchema, date_order: str) -> ExtractionOutput:
    ctx = _Ctx(pages, schema.rules.date_order if schema.rules.date_order != "workspace" else date_order)
    order_basis = "template" if schema.rules.date_order != "workspace" else "workspace"
    by_key = {f.key: f for f in schema.fields}
    results: dict[str, FieldResult] = {}

    # Currency and the table go first: money parsing and region rules depend on them.
    cur_cands = extract_currency(ctx) if "currency" in by_key or any(f.type == "money" for f in schema.fields) else []
    cur_best, cur_alts, cur_issues = _choose("currency", cur_cands)
    currency = cur_best.value if cur_best else None
    if order_basis == "workspace" and currency in CURRENCY_DATE_ORDER:
        ctx.date_order = CURRENCY_DATE_ORDER[currency]
        order_basis = f"currency:{currency}"

    table_field = next((f for f in schema.fields if f.type == "table"), None)
    rows: list[dict[str, Any]] = []
    row_evidence: list[dict[str, Any]] = []
    rows_conf = 0.0
    if table_field:
        with_sku = any(c.key == "sku" for c in (table_field.columns or []))
        rows, row_evidence, rows_conf = extract_line_items(ctx, currency, with_sku)
    else:
        extract_line_items(ctx, currency, False)  # still locate the table for region rules

    for pos, fd in enumerate(schema.fields):
        fr = FieldResult(fd.key, fd.label, fd.type, fd.required, pos)
        results[fd.key] = fr
        if fd.type == "table":
            if rows:
                fr.value = rows
                fr.raw_text = f"{len(rows)} rows"
                fr.confidence = round(rows_conf, 3)
                fr.basis = [
                    {"signal": "table_row", "effect": f"base {rows_conf:.2f}"},
                    {"signal": "rows_found", "effect": str(len(rows))},
                ]
                fr.evidence = {
                    "page": row_evidence[0]["page"],
                    "start": row_evidence[0]["start"],
                    "end": row_evidence[-1]["end"]
                    if row_evidence[-1]["page"] == row_evidence[0]["page"]
                    else row_evidence[0]["end"],
                    "text": row_evidence[0]["text"],
                    "rows": row_evidence,
                    "boxes": row_evidence[0]["boxes"],
                    "coordinate_source": pages[row_evidence[0]["page"] - 1].text_source
                    if row_evidence[0]["boxes"]
                    else "none",
                }
            continue
        if fd.key == "currency":
            best, alts, issues = cur_best, cur_alts, cur_issues
        else:
            pats = _patterns_for(fd)
            if fd.key in ("supplier_name", "buyer_name"):
                cands = extract_header_name(ctx, fd.key)
                if fd.key == "supplier_name":
                    cands += extract_string(
                        ctx, fd.key, [(r"supplier|from|sold\s*by", 0)] + [(re.escape(a), 1) for a in fd.aliases]
                    )
            elif fd.key == "vendor_name":
                cands = extract_string(ctx, fd.key, pats)
            elif fd.type == "date":
                cands = extract_date(ctx, fd.key, pats)
            elif fd.type == "money":
                cands = extract_money(ctx, fd.key, pats, currency, below_table_only=fd.key in ("subtotal", "tax"))
            elif fd.type == "identifier":
                cands = extract_identifier(ctx, fd.key, pats)
            else:
                cands = extract_string(ctx, fd.key, pats)
            best, alts, issues = _choose(fd.key, cands)
        if best is None:
            continue
        signals = list(best.signals)
        if alts:
            signals.append({"signal": "conflicting_candidates", "mult": 0.5})
        if fd.pattern and isinstance(best.value, str) and not re.fullmatch(fd.pattern, best.value):
            signals.append({"signal": "pattern_mismatch", "delta": -0.25})
        fr.confidence, fr.basis = score(best.method, best.page, signals)
        fr.value = best.value
        fr.raw_text = best.raw_text
        fr.evidence = best.evidence()
        fr.alternatives = [{"value": a.value, "raw_text": a.raw_text, "evidence": a.evidence()} for a in alts]
        fr.issues = best.issues + issues

    doc_issues: list[dict[str, Any]] = []
    hits = find_instruction_like(pages)
    if hits:
        doc_issues.append(
            issue(
                "untrusted_instructions",
                "warning",
                "The document contains text addressed to automated systems. It was treated as "
                "data and not followed. Review the highlighted lines.",
                evidence=hits[:5],
            )
        )
    return ExtractionOutput(
        fields=list(results.values()),
        document_issues=doc_issues,
        signals={
            "instruction_like_lines": len(hits),
            "table_rows": len(rows),
            "date_order": ctx.date_order,
            "date_order_basis": order_basis,
            "table_pages": sorted(ctx.table_start),
        },
        provider="deterministic",
        provider_version=VERSION,
    )


def word_boxes(words: list[Word]) -> list[list[float]]:
    return [w.b for w in words if w.b]
