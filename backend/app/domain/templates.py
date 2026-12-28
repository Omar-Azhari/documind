"""Versioned extraction templates (typed schemas) and their validation."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

FieldType = Literal["string", "identifier", "date", "money", "currency", "decimal", "table"]


class ColumnDef(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    label: str = Field(min_length=1, max_length=80)
    type: Literal["string", "identifier", "decimal", "money"]
    required: bool = False


class FieldDef(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    label: str = Field(min_length=1, max_length=80)
    type: FieldType
    required: bool = False
    pattern: str | None = Field(default=None, max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=12)
    description: str | None = Field(default=None, max_length=300)
    columns: list[ColumnDef] | None = None

    @field_validator("pattern")
    @classmethod
    def _valid_regex(cls, v: str | None) -> str | None:
        if v is not None:
            try:
                re.compile(v)
            except re.error as exc:
                raise ValueError(f"invalid regular expression: {exc}") from exc
        return v

    @field_validator("aliases")
    @classmethod
    def _aliases(cls, v: list[str]) -> list[str]:
        clean = [a.strip() for a in v if a.strip()]
        if any(len(a) > 60 for a in clean):
            raise ValueError("aliases must be at most 60 characters")
        return clean

    @model_validator(mode="after")
    def _table_columns(self) -> FieldDef:
        if self.type == "table" and not self.columns:
            raise ValueError("table fields need at least one column")
        if self.type != "table" and self.columns:
            raise ValueError("only table fields have columns")
        return self


class Rules(BaseModel):
    check_line_arithmetic: bool = True
    check_subtotal: bool = True
    check_total: bool = True
    sum_tolerance_minor: int = Field(default=1, ge=0, le=100)
    date_order: Literal["workspace", "DMY", "MDY"] = "workspace"
    due_after_issue: bool = True
    low_confidence_threshold: float = Field(default=0.6, ge=0, le=1)


class TemplateSchema(BaseModel):
    doc_type: Literal["invoice", "purchase_order"]
    fields: list[FieldDef] = Field(min_length=1, max_length=60)
    rules: Rules = Field(default_factory=Rules)

    @model_validator(mode="after")
    def _unique_keys(self) -> TemplateSchema:
        keys = [f.key for f in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError("field keys must be unique")
        if sum(1 for f in self.fields if f.type == "table") > 1:
            raise ValueError("at most one table field is supported")
        return self


LINE_COLUMNS_INVOICE = [
    {"key": "description", "label": "Description", "type": "string", "required": True},
    {"key": "quantity", "label": "Quantity", "type": "decimal"},
    {"key": "unit_price", "label": "Unit price", "type": "money"},
    {"key": "amount", "label": "Amount", "type": "money", "required": True},
]

DEFAULT_TEMPLATES: dict[str, dict[str, Any]] = {
    "invoice": {
        "doc_type": "invoice",
        "fields": [
            {"key": "supplier_name", "label": "Supplier", "type": "string", "required": True},
            {
                "key": "invoice_number",
                "label": "Invoice number",
                "type": "identifier",
                "required": True,
                "pattern": r"^[A-Z0-9][A-Z0-9\-/]{2,31}$",
            },
            {"key": "invoice_date", "label": "Invoice date", "type": "date", "required": True},
            {"key": "due_date", "label": "Due date", "type": "date"},
            {"key": "po_reference", "label": "PO reference", "type": "identifier", "pattern": r"^PO-\d{4}-\d{3,5}$"},
            {"key": "currency", "label": "Currency", "type": "currency", "required": True},
            {"key": "subtotal", "label": "Subtotal", "type": "money"},
            {"key": "tax", "label": "Tax", "type": "money"},
            {"key": "total", "label": "Total", "type": "money", "required": True},
            {"key": "payment_terms", "label": "Payment terms", "type": "string"},
            {"key": "line_items", "label": "Line items", "type": "table", "columns": LINE_COLUMNS_INVOICE},
        ],
        "rules": {},
    },
    "purchase_order": {
        "doc_type": "purchase_order",
        "fields": [
            {
                "key": "po_number",
                "label": "PO number",
                "type": "identifier",
                "required": True,
                "pattern": r"^PO-\d{4}-\d{3,5}$",
            },
            {"key": "buyer_name", "label": "Buyer", "type": "string", "required": True},
            {"key": "vendor_name", "label": "Vendor", "type": "string", "required": True},
            {"key": "order_date", "label": "Order date", "type": "date", "required": True},
            {"key": "delivery_date", "label": "Delivery date", "type": "date"},
            {"key": "currency", "label": "Currency", "type": "currency", "required": True},
            {"key": "subtotal", "label": "Subtotal", "type": "money"},
            {"key": "total", "label": "Order total", "type": "money", "required": True},
            {
                "key": "line_items",
                "label": "Line items",
                "type": "table",
                "columns": [{"key": "sku", "label": "SKU", "type": "identifier"}, *LINE_COLUMNS_INVOICE],
            },
        ],
        "rules": {"check_total": False},
    },
}


def example_output(schema: TemplateSchema) -> dict[str, Any]:
    """Shape of the JSON a document of this template exports, derived from the schema (placeholder values only).

    Values are type placeholders, not real data: identifiers show the field key, dates a fixed ISO date and money
    the {amount, minor, currency} triple with exact minor units.
    """

    def sample(kind: str, key: str) -> Any:
        if kind == "identifier":
            return f"<{key}>"
        if kind == "string":
            return f"<{key} text>"
        if kind == "date":
            return "2026-01-31"
        if kind == "currency":
            return "EUR"
        if kind == "decimal":
            return "2"
        if kind == "money":
            return {"amount": "125.50", "minor": 12550, "currency": "EUR"}
        return None

    out: dict[str, Any] = {}
    for f in schema.fields:
        if f.type == "table":
            out[f.key] = [{c.key: sample(c.type, c.key) for c in (f.columns or [])}]
        else:
            out[f.key] = sample(f.type, f.key)
    return {"document_type": schema.doc_type, "fields": out}
