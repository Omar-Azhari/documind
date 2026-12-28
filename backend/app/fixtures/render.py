"""Render synthetic specs to PDF / text with fpdf2 (core fonts only, deterministic output)."""

from __future__ import annotations

import io
import random
from datetime import UTC, date, datetime
from decimal import Decimal

from fpdf import FPDF

from app.fixtures.specs import InvoiceSpec, Item, PolicySpec, PurchaseOrderSpec

FIXED_DATE = datetime(2026, 7, 1, tzinfo=UTC)


def fmt_date(d: date, style: str) -> str:
    if style == "iso":
        return d.isoformat()
    if style == "dmy_slash":
        return d.strftime("%d/%m/%Y")
    if style == "mdy_slash":
        return d.strftime("%m/%d/%Y")
    if style == "mdy_name":
        return d.strftime("%B %d, %Y").replace(" 0", " ")
    return d.strftime("%d %B %Y").lstrip("0")


def fmt_num(v: Decimal, style: str = "en", places: int = 2) -> str:
    s = f"{v:,.{places}f}"
    if style == "eu":
        s = s.replace(",", "_").replace(".", ",").replace("_", ".")
    return s


def fmt_qty(q: Decimal) -> str:
    return format(q.normalize(), "f")


class Pdf(FPDF):
    def __init__(self, size: str = "A4") -> None:
        super().__init__(unit="pt", format=size)
        self.set_creation_date(FIXED_DATE)
        self.set_auto_page_break(False)
        self.set_margins(48, 48, 48)
        self.footer_text: str | None = None

    def t(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 10,
        bold: bool = False,
        align: str = "L",
        color: tuple[int, int, int] = (20, 24, 31),
    ) -> None:
        self.set_font("Helvetica", "B" if bold else "", size)
        self.set_text_color(*color)
        w = self.get_string_width(text)
        if align == "R":
            x -= w
        elif align == "C":
            x -= w / 2
        self.text(x, y, text)

    def rule(self, y: float, x0: float = 48, x1: float | None = None, grey: int = 190) -> None:
        self.set_draw_color(grey, grey, grey)
        self.set_line_width(0.6)
        self.line(x0, y, x1 or (self.w - 48), y)


def _pdf_bytes(pdf: FPDF) -> bytes:
    return bytes(pdf.output())


# ---------------------------------------------------------------- invoices


def _money(spec: InvoiceSpec | PurchaseOrderSpec, v: Decimal) -> str:
    prefix = getattr(spec, "money_prefix", "")
    return f"{prefix}{fmt_num(v, spec.number_style)}"


def _items_table(
    pdf: Pdf,
    spec: InvoiceSpec | PurchaseOrderSpec,
    items: list[Item],
    y: float,
    headers: tuple[str, str, str, str],
    with_sku: bool = False,
) -> float:
    right = pdf.w - 48
    cols = {"desc": 48, "qty": 360, "unit": 450, "amount": right}
    if with_sku:
        cols = {"sku": 48, "desc": 140, "qty": 370, "unit": 455, "amount": right}
        pdf.t(cols["sku"], y, "SKU", 9, True)
    pdf.t(cols["desc"], y, headers[0], 9, True)
    pdf.t(cols["qty"], y, headers[1], 9, True, "R")
    pdf.t(cols["unit"], y, headers[2], 9, True, "R")
    pdf.t(cols["amount"], y, headers[3], 9, True, "R")
    pdf.rule(y + 6)
    y += 22
    for it in items:
        if with_sku and it.sku:
            pdf.t(cols["sku"], y, it.sku, 9)
        pdf.t(cols["desc"], y, it.description, 9.5)
        pdf.t(cols["qty"], y, fmt_qty(it.quantity), 9.5, align="R")
        pdf.t(cols["unit"], y, fmt_num(it.unit_price, spec.number_style), 9.5, align="R")
        pdf.t(cols["amount"], y, fmt_num(it.amount, spec.number_style), 9.5, align="R")
        y += 17
    pdf.rule(y - 8)
    return y


def _totals(pdf: Pdf, spec: InvoiceSpec, y: float, labels: tuple[str, str, str]) -> float:
    right = pdf.w - 48
    pdf.t(360, y, labels[0], 10)
    pdf.t(right, y, _money(spec, spec.subtotal), 10, align="R")
    y += 17
    pdf.t(360, y, spec.tax_label if labels[1] == "{tax}" else labels[1], 10)
    pdf.t(right, y, _money(spec, spec.tax), 10, align="R")
    y += 20
    pdf.t(360, y, labels[2], 11, True)
    pdf.t(
        right,
        y,
        f"{_money(spec, spec.total)} {spec.currency}" if not spec.money_prefix else _money(spec, spec.total),
        11,
        True,
        "R",
    )
    return y + 24


def _notes(pdf: Pdf, spec: InvoiceSpec, y: float) -> float:
    if spec.payment_terms:
        pdf.t(48, y, f"Payment terms: {spec.payment_terms}", 9.5)
        y += 15
    pdf.t(48, y, f"All amounts in {spec.currency}.", 9.5)
    y += 15
    for note in spec.notes:
        pdf.t(48, y, note, 9, color=(70, 74, 82))
        y += 14
    return y


def render_invoice_classic(spec: InvoiceSpec) -> bytes:
    pdf = Pdf(spec.page_size)
    pdf.add_page()
    right = pdf.w - 48
    pdf.t(48, 70, spec.supplier, 17, True)
    y = 88.0
    for line in spec.supplier_lines:
        pdf.t(48, y, line, 9, color=(80, 84, 92))
        y += 12
    pdf.t(right, 70, "INVOICE", 20, True, "R", color=(40, 60, 110))
    meta_y = 100
    meta: list[tuple[str, str]] = []
    if spec.invoice_number:
        meta.append(("Invoice No.:", spec.invoice_number))
    meta.append(("Invoice Date:", fmt_date(spec.invoice_date, spec.date_style)))
    if spec.due_date:
        meta.append(("Due Date:", fmt_date(spec.due_date, spec.date_style)))
    if spec.po_reference:
        meta.append(("PO Reference:", spec.po_reference))
    for label, value in meta:
        pdf.t(370, meta_y, label, 9.5, True)
        pdf.t(right, meta_y, value, 9.5, align="R")
        meta_y += 15
    y = max(y, meta_y) + 18
    pdf.t(48, y, "Bill To", 9.5, True)
    y += 14
    for line in spec.bill_to:
        pdf.t(48, y, line, 9.5)
        y += 12
    y += 24
    y = _items_table(pdf, spec, spec.items, y, ("Description", "Qty", "Unit Price", "Amount"))
    y = _totals(pdf, spec, y + 6, ("Subtotal", "{tax}", "Total Due"))
    _notes(pdf, spec, y + 10)
    pdf.t(pdf.w / 2, pdf.h - 30, "Page 1 of 1", 8, align="C", color=(120, 120, 120))
    return _pdf_bytes(pdf)


def render_invoice_modern(spec: InvoiceSpec) -> bytes:
    pdf = Pdf("Letter")
    pdf.add_page()
    pdf.t(48, 64, "Tax Invoice", 11, True, color=(40, 60, 110))
    pdf.t(48, 90, spec.supplier, 16, True)
    y = 106.0
    for line in spec.supplier_lines:
        pdf.t(48, y, line, 9, color=(80, 84, 92))
        y += 12
    y += 16
    # Stacked header: labels on one row, values underneath.
    cols = [
        (48, "Invoice Number", spec.invoice_number or ""),
        (200, "Issue Date", fmt_date(spec.invoice_date, spec.date_style)),
        (340, "Payment Due", fmt_date(spec.due_date, spec.date_style) if spec.due_date else ""),
        (470, "Customer PO", spec.po_reference or ""),
    ]
    for x, label, value in cols:
        if not value:
            continue
        pdf.t(x, y, label, 8.5, True, color=(90, 94, 102))
        pdf.t(x, y + 14, value, 10.5)
    y += 44
    pdf.t(48, y, "Billed to", 8.5, True, color=(90, 94, 102))
    y += 14
    for line in spec.bill_to:
        pdf.t(48, y, line, 9.5)
        y += 12
    y += 22
    y = _items_table(pdf, spec, spec.items, y, ("Item", "Quantity", "Rate", "Line Total"))
    y = _totals(pdf, spec, y + 6, ("Net amount", "{tax}", "Amount Due"))
    _notes(pdf, spec, y + 10)
    return _pdf_bytes(pdf)


def render_invoice_ledger(spec: InvoiceSpec) -> bytes:
    """Three-page invoice. Page 1 has a summary box; the table runs to page 3, where the totals are."""
    pdf = Pdf("Letter")
    right = pdf.w - 48
    per_page = [10, 16]
    chunks = [
        spec.items[: per_page[0]],
        spec.items[per_page[0] : per_page[0] + per_page[1]],
        spec.items[per_page[0] + per_page[1] :],
    ]
    for page_index, chunk in enumerate(chunks):
        pdf.add_page()
        if page_index == 0:
            pdf.t(48, 70, spec.supplier, 16, True)
            y = 86.0
            for line in spec.supplier_lines:
                pdf.t(48, y, line, 9, color=(80, 84, 92))
                y += 12
            pdf.t(right, 70, "INVOICE", 20, True, "R", color=(40, 60, 110))
            # Summary box
            pdf.set_draw_color(150, 150, 150)
            pdf.rect(352, 92, right - 352, 58)
            pdf.t(362, 110, "Account summary", 9, True)
            pdf.t(362, 128, "Balance due", 10)
            pdf.t(right - 10, 128, f"{_money(spec, spec.summary_total or spec.total)}", 10, True, "R")
            pdf.t(362, 143, f"Due {fmt_date(spec.due_date, spec.date_style)}" if spec.due_date else "", 8.5)
            y = 172.0
            meta = [
                ("Invoice No.:", spec.invoice_number or ""),
                ("Invoice Date:", fmt_date(spec.invoice_date, spec.date_style)),
                ("PO Reference:", spec.po_reference or ""),
            ]
            for label, value in meta:
                pdf.t(48, y, label, 9.5, True)
                pdf.t(140, y, value, 9.5)
                y += 15
            y += 8
            pdf.t(48, y, "Bill To", 9.5, True)
            y += 14
            for line in spec.bill_to:
                pdf.t(48, y, line, 9.5)
                y += 12
            y += 20
        else:
            pdf.t(48, 64, f"{spec.supplier} - Invoice {spec.invoice_number} (continued)", 10, True)
            y = 96.0
        y = _items_table(pdf, spec, chunk, y, ("Description", "Qty", "Unit Price", "Amount"))
        if page_index == 2:
            y = _totals(pdf, spec, y + 6, ("Subtotal", "{tax}", "TOTAL DUE"))
            _notes(pdf, spec, y + 10)
        else:
            pdf.t(right, y + 4, "Continued on next page", 8.5, align="R", color=(110, 110, 110))
        pdf.t(pdf.w / 2, pdf.h - 30, f"Page {page_index + 1} of 3", 8, align="C", color=(120, 120, 120))
    return _pdf_bytes(pdf)


def render_invoice_text(spec: InvoiceSpec) -> bytes:
    w = 78
    out = [spec.supplier, *spec.supplier_lines, "", "INVOICE".rjust(w), ""]
    out.append(f"Invoice No.: {spec.invoice_number}")
    out.append(f"Invoice Date: {fmt_date(spec.invoice_date, spec.date_style)}")
    if spec.due_date:
        out.append(f"Due Date: {fmt_date(spec.due_date, spec.date_style)}")
    out += ["", "Bill To", *spec.bill_to, ""]
    out.append(f"{'Description':<42}{'Qty':>8}{'Unit Price':>13}{'Amount':>15}")
    out.append("-" * w)
    for it in spec.items:
        out.append(f"{it.description:<42}{fmt_qty(it.quantity):>8}{fmt_num(it.unit_price):>13}{fmt_num(it.amount):>15}")
    out.append("-" * w)
    out.append(f"{'Subtotal':<63}{fmt_num(spec.subtotal):>15}")
    out.append(f"{spec.tax_label:<63}{fmt_num(spec.tax):>15}")
    out.append(f"{'Total Due':<63}{fmt_num(spec.total) + ' ' + spec.currency:>15}")
    out += [
        "",
        f"Payment terms: {spec.payment_terms}" if spec.payment_terms else "",
        f"All amounts in {spec.currency}.",
    ]
    return ("\n".join(out) + "\n").encode("utf-8")


def render_invoice_scan(spec: InvoiceSpec) -> bytes:
    """Image-only PDF: the classic layout rasterised, rotated slightly and speckled (no text layer)."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    clean = render_invoice_classic(spec)
    page = pdfium.PdfDocument(clean)[0]
    img = page.render(scale=1.4).to_pil().convert("L")
    rng = random.Random(spec.key)
    img = img.rotate(rng.uniform(-1.2, 1.2), expand=False, fillcolor=255, resample=Image.Resampling.BICUBIC)
    px = img.load()
    assert px is not None
    for _ in range(img.width * img.height // 160):
        x, y = rng.randrange(img.width), rng.randrange(img.height)
        px[x, y] = rng.choice((0, 90, 160))
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    pdf = Pdf(spec.page_size)
    pdf.add_page()
    pdf.image(io.BytesIO(buf.getvalue()), x=0, y=0, w=pdf.w, h=pdf.h)
    return _pdf_bytes(pdf)


def render_invoice(spec: InvoiceSpec) -> tuple[bytes, str]:
    if spec.layout == "text":
        return render_invoice_text(spec), "txt"
    fn = {
        "classic": render_invoice_classic,
        "modern": render_invoice_modern,
        "ledger": render_invoice_ledger,
        "scan": render_invoice_scan,
    }[spec.layout]
    return fn(spec), "pdf"


# ---------------------------------------------------------------- purchase orders


def render_po(spec: PurchaseOrderSpec) -> bytes:
    pdf = Pdf("Letter")
    pdf.add_page()
    right = pdf.w - 48
    pdf.t(48, 66, spec.buyer, 15, True)
    y = 82.0
    for line in spec.buyer_lines:
        pdf.t(48, y, line, 9, color=(80, 84, 92))
        y += 12
    pdf.t(right, 66, "PURCHASE ORDER", 17, True, "R", color=(40, 60, 110))
    meta = [("PO Number:", spec.po_number), ("Order Date:", fmt_date(spec.order_date, spec.date_style))]
    if spec.delivery_date:
        meta.append(("Delivery Date:", fmt_date(spec.delivery_date, spec.date_style)))
    meta.append(("Currency:", spec.currency))
    my = 96
    for label, value in meta:
        pdf.t(380, my, label, 9.5, True)
        pdf.t(right, my, value, 9.5, align="R")
        my += 15
    y = max(y, my) + 20
    pdf.t(48, y, "Vendor:", 9.5, True)
    pdf.t(320, y, "Ship To:", 9.5, True)
    vy = y + 14
    for line in [spec.vendor, *spec.vendor_lines]:
        pdf.t(48, vy, line, 9.5)
        vy += 12
    sy = y + 14
    for line in spec.ship_to or [spec.buyer, *spec.buyer_lines]:
        pdf.t(320, sy, line, 9.5)
        sy += 12
    y = max(vy, sy) + 26
    y = _items_table(pdf, spec, spec.items, y, ("Description", "Qty", "Unit Price", "Amount"), with_sku=True)
    y += 6
    pdf.t(380, y, "Subtotal", 10)
    pdf.t(right, y, fmt_num(spec.subtotal, spec.number_style), 10, align="R")
    y += 17
    if spec.tax_rate:
        pdf.t(380, y, f"Tax {int(spec.tax_rate * 100)}%", 10)
        pdf.t(right, y, fmt_num(spec.tax, spec.number_style), 10, align="R")
        y += 17
    pdf.t(380, y + 3, "Order Total", 11, True)
    pdf.t(right, y + 3, f"{fmt_num(spec.total, spec.number_style)} {spec.currency}", 11, True, "R")
    y += 34
    pdf.t(48, y, f"Requested by: {spec.requested_by}", 9.5)
    y += 15
    for note in spec.notes:
        pdf.t(48, y, note, 9, color=(70, 74, 82))
        y += 14
    pdf.t(48, pdf.h - 60, "Authorised signature: ______________________", 9)
    return _pdf_bytes(pdf)


# ---------------------------------------------------------------- policies


def _wrap(pdf: Pdf, text: str, width: float, size: float) -> list[str]:
    pdf.set_font("Helvetica", "", size)
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if pdf.get_string_width(trial) <= width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def render_policy(spec: PolicySpec) -> tuple[bytes, str]:
    if spec.fmt == "txt":
        out = [spec.title.upper(), f"Owner: {spec.owner}", f"Effective: {spec.effective.isoformat()}", ""]
        for heading, paras in spec.sections:
            out += [heading, "-" * len(heading)]
            for p in paras:
                out += [p, ""]
        return ("\n".join(out)).encode("utf-8"), "txt"
    pdf = Pdf("A4")
    pdf.add_page()
    pdf.t(56, 80, spec.title, 18, True)
    pdf.t(56, 100, f"Owner: {spec.owner}    Effective: {spec.effective.isoformat()}", 9, color=(90, 94, 102))
    y = 136.0
    page = 1
    for heading, paras in spec.sections:
        if y > pdf.h - 140:
            pdf.t(pdf.w / 2, pdf.h - 30, f"Page {page}", 8, align="C", color=(120, 120, 120))
            pdf.add_page()
            page += 1
            y = 80.0
        pdf.t(56, y, heading, 12, True)
        y += 20
        for p in paras:
            for line in _wrap(pdf, p, pdf.w - 112, 10.5):
                pdf.t(56, y, line, 10.5)
                y += 15
            y += 8
        y += 8
        # Keep the documents long enough to span pages so page citations matter.
        if heading.startswith("3."):
            y = pdf.h  # force a page break after section 3
    pdf.t(pdf.w / 2, pdf.h - 30, f"Page {page}", 8, align="C", color=(120, 120, 120))
    return _pdf_bytes(pdf), "pdf"


# ---------------------------------------------------------------- invalid files for tests and demos


def encrypted_pdf() -> bytes:
    pdf = Pdf()
    pdf.add_page()
    pdf.t(48, 80, "Confidential statement (synthetic test file)", 14, True)
    pdf.set_encryption(owner_password="owner-test-only", user_password="user-test-only")  # noqa: S106
    return _pdf_bytes(pdf)


def damaged_pdf() -> bytes:
    """Valid header and EOF marker, but the object structure is garbage. Passes upload checks, fails parse."""
    body = b"".join(bytes([(i * 37 + 11) % 251]) for i in range(4000))
    return b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog /Pages 9 0 R >>\n" + body + b"\n%%EOF\n"
