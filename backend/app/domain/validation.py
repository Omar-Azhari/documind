"""Schema and business-rule validation over the *current* field values.

Runs after extraction and again after every review edit. Severity semantics:
    error   - blocks approval until the value is corrected (or the field is fixed upstream)
    warning - shown to the reviewer; does not block approval
Extraction-time issues (conflicting values, ambiguous dates, ambiguous currency symbols) are marked
`resolved` once a reviewer accepts or corrects the field: a human made the call. Arithmetic rules are always
re-evaluated, so accepting a wrong total does not make the mismatch go away.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.extraction.base import issue
from app.domain.money import CURRENCY_EXPONENT, format_money, multiply_to_minor
from app.domain.templates import TemplateSchema

HUMAN_RESOLVABLE = {
    "conflicting_values",
    "ambiguous_date",
    "currency_symbol_ambiguous",
    "low_confidence",
    "amount_precision",
    "pattern_mismatch",
}


@dataclass
class FieldState:
    key: str
    value: Any
    review_status: str = "pending"
    confidence: float | None = None
    extraction_issues: list[dict[str, Any]] = field(default_factory=list)


def _is_money(v: Any) -> bool:
    return isinstance(v, dict) and isinstance(v.get("minor"), int) and isinstance(v.get("currency"), str)


def _parse_iso(v: Any) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def check_value_shape(ftype: str, value: Any, pattern: str | None = None) -> list[dict[str, Any]]:
    """Type validation for a single value (also used to validate reviewer input)."""
    if value is None:
        return []
    out: list[dict[str, Any]] = []
    if ftype in ("string", "identifier"):
        if not isinstance(value, str) or not value.strip():
            out.append(issue("invalid_type", "error", "Expected text."))
        elif pattern and not re.fullmatch(pattern, value):
            out.append(issue("pattern_mismatch", "warning", f"'{value}' does not match the expected format."))
    elif ftype == "date":
        if _parse_iso(value) is None:
            out.append(issue("invalid_date", "error", "Expected a date in YYYY-MM-DD format."))
    elif ftype == "currency":
        if value not in CURRENCY_EXPONENT:
            out.append(issue("unsupported_currency", "error", f"'{value}' is not a supported ISO 4217 code."))
    elif ftype == "money":
        if not _is_money(value):
            out.append(issue("invalid_money", "error", "Expected an amount with a currency."))
    elif ftype == "decimal":
        try:
            Decimal(str(value))
        except InvalidOperation:
            out.append(issue("invalid_number", "error", "Expected a number."))
    elif ftype == "table" and not isinstance(value, list):
        out.append(issue("invalid_table", "error", "Expected a list of rows."))
    return out


def validate(
    schema: TemplateSchema,
    states: dict[str, FieldState],
    extraction_doc_issues: list[dict[str, Any]] | None = None,
    low_confidence_threshold: float | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    rules = schema.rules
    threshold = low_confidence_threshold if low_confidence_threshold is not None else rules.low_confidence_threshold
    per_field: dict[str, list[dict[str, Any]]] = {f.key: [] for f in schema.fields}
    doc_issues: list[dict[str, Any]] = [dict(i) for i in (extraction_doc_issues or [])]

    def current(key: str) -> Any:
        st = states.get(key)
        if st is None or st.review_status == "rejected":
            return None
        return st.value

    for fd in schema.fields:
        st = states.get(fd.key)
        reviewed = st is not None and st.review_status in ("accepted", "corrected")
        for raw_issue in st.extraction_issues if st else []:
            i = dict(raw_issue)
            if reviewed and i["code"] in HUMAN_RESOLVABLE:
                i["resolved"] = True
            per_field[fd.key].append(i)
        value = current(fd.key)
        if value is None or value == [] or value == "":
            if fd.required:
                why = "was rejected by a reviewer" if st and st.review_status == "rejected" else "was not found"
                per_field[fd.key].append(issue("missing_required", "error", f"{fd.label} is required and {why}."))
            continue
        per_field[fd.key].extend(check_value_shape(fd.type, value, fd.pattern))
        if st and st.review_status == "pending" and st.confidence is not None and st.confidence < threshold:
            per_field[fd.key].append(
                issue(
                    "low_confidence",
                    "warning",
                    f"Heuristic score {st.confidence:.2f} is below {threshold:.2f}. Check the value against the page.",
                )
            )

    currency = current("currency")
    # Every money value must be in the document currency.
    if isinstance(currency, str):
        for fd in schema.fields:
            v = current(fd.key)
            if fd.type == "money" and _is_money(v) and v["currency"] != currency:
                per_field[fd.key].append(
                    issue(
                        "currency_mismatch",
                        "error",
                        f"Amount is in {v['currency']} but the document currency is {currency}.",
                    )
                )

    issue_d, due_d = (
        _parse_iso(current("invoice_date") or current("order_date")),
        _parse_iso(current("due_date") or current("delivery_date")),
    )
    if rules.due_after_issue and issue_d and due_d and due_d < issue_d:
        key = "due_date" if "due_date" in per_field else "delivery_date"
        per_field.setdefault(key, []).append(
            issue("date_order", "warning", "This date is earlier than the issue/order date.")
        )

    tol = rules.sum_tolerance_minor
    table_key = next((f.key for f in schema.fields if f.type == "table"), None)
    rows = current(table_key) if table_key else None
    table_key = table_key or ""
    line_sum: int | None = None
    if isinstance(rows, list) and rows:
        line_sum = 0
        for idx, row in enumerate(rows):
            amt: Any = row.get("amount") if isinstance(row, dict) else None
            if not _is_money(amt):
                per_field[table_key].append(issue("row_missing_amount", "error", f"Row {idx + 1} has no amount."))
                line_sum = None
                break
            line_sum += amt["minor"]
            if rules.check_line_arithmetic and row.get("quantity") and _is_money(row.get("unit_price")):
                try:
                    expected = multiply_to_minor(
                        Decimal(str(row["quantity"])), row["unit_price"]["minor"], amt["currency"]
                    )
                except InvalidOperation:
                    continue
                if abs(expected - amt["minor"]) > tol:
                    per_field[table_key].append(
                        issue(
                            "line_amount_mismatch",
                            "warning",
                            f"Row {idx + 1}: {row['quantity']} x "
                            f"{format_money(row['unit_price']['minor'], amt['currency'])}"
                            f" = {format_money(expected, amt['currency'])}, but the row says "
                            f"{format_money(amt['minor'], amt['currency'])}.",
                            row=idx,
                        )
                    )

    subtotal, tax, total = current("subtotal"), current("tax"), current("total")
    cur = currency if isinstance(currency, str) else "USD"
    if (
        rules.check_subtotal
        and line_sum is not None
        and _is_money(subtotal)
        and abs(subtotal["minor"] - line_sum) > tol
    ):
        per_field["subtotal"].append(
            issue(
                "subtotal_mismatch",
                "error",
                f"Line items sum to {format_money(line_sum, cur)} but the subtotal is "
                f"{format_money(subtotal['minor'], cur)}.",
                expected_minor=line_sum,
            )
        )
    if rules.check_total and _is_money(total):
        base = subtotal["minor"] if _is_money(subtotal) else line_sum
        if base is not None:
            tax_minor = tax["minor"] if _is_money(tax) else 0
            expected_total = base + tax_minor
            if abs(total["minor"] - expected_total) > tol:
                basis = "subtotal" if _is_money(subtotal) else "line items"
                per_field["total"].append(
                    issue(
                        "total_mismatch",
                        "error",
                        f"{basis.capitalize()} {format_money(base, cur)} + tax {format_money(tax_minor, cur)} = "
                        f"{format_money(expected_total, cur)}, but the stated total is "
                        f"{format_money(total['minor'], cur)}.",
                        expected_minor=expected_total,
                    )
                )
    return per_field, doc_issues


def blocking_issues(
    per_field: dict[str, list[dict[str, Any]]], doc_issues: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    out = []
    for key, issues in per_field.items():
        for i in issues:
            if i["severity"] == "error" and not i.get("resolved"):
                out.append({**i, "field": key})
    out += [i for i in doc_issues if i["severity"] == "error" and not i.get("resolved")]
    return out
