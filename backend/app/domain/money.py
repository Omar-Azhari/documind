"""Exact money handling. Amounts are Decimal while parsing and integer minor units at rest.

JSON shape of a money value: {"amount": "1234.50", "minor": 123450, "currency": "EUR"}
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CURRENCY_EXPONENT: dict[str, int] = {
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "CAD": 2,
    "AUD": 2,
    "NZD": 2,
    "CHF": 2,
    "SEK": 2,
    "NOK": 2,
    "DKK": 2,
    "SGD": 2,
    "INR": 2,
    "ZAR": 2,
    "MXN": 2,
    "JPY": 0,
    "KRW": 0,
}
# "$" is deliberately mapped with an ambiguity flag: it is used by USD, CAD, AUD, NZD, SGD, MXN ...
SYMBOLS: dict[str, tuple[str, bool]] = {
    "$": ("USD", True),
    "€": ("EUR", False),
    "£": ("GBP", False),
    "¥": ("JPY", True),
    "₹": ("INR", False),
}

AMOUNT_RE = re.compile(
    r"(?P<neg>-|\()?\s*(?P<sym>[$€£¥₹])?\s*(?P<num>\d{1,3}(?:[,.']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"\s*(?P<code>[A-Z]{3})?\)?"
)


class MoneyParseError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedAmount:
    amount: Decimal
    symbol_currency: str | None
    symbol_ambiguous: bool
    code_currency: str | None
    raw: str


def parse_decimal(num: str) -> Decimal:
    """Parse '1,234.56', '1.234,56', '1 234,56', "1'234.56" and plain numbers exactly."""
    s = num.strip().replace(" ", "").replace("'", "").replace("\u00a0", "")
    if not s:
        raise MoneyParseError("empty number")
    if "," in s and "." in s:
        dec_sep = "," if s.rfind(",") > s.rfind(".") else "."
        thou_sep = "." if dec_sep == "," else ","
        s = s.replace(thou_sep, "").replace(dec_sep, ".")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", ".") if len(tail) in (1, 2) and head.count(",") == 0 else s.replace(",", "")
    elif s.count(".") > 1 or re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return Decimal(s)
    except InvalidOperation as exc:
        raise MoneyParseError(f"not a number: {num!r}") from exc


def find_amounts(text: str) -> list[ParsedAmount]:
    out: list[ParsedAmount] = []
    for m in AMOUNT_RE.finditer(text):
        try:
            value = parse_decimal(m.group("num"))
        except MoneyParseError:
            continue
        if m.group("neg"):
            value = -value
        sym = m.group("sym")
        sym_cur, ambiguous = SYMBOLS.get(sym, (None, False)) if sym else (None, False)
        code = m.group("code") if m.group("code") in CURRENCY_EXPONENT else None
        out.append(ParsedAmount(value, sym_cur, ambiguous, code, m.group(0).strip()))
    return out


def to_minor(amount: Decimal, currency: str) -> int:
    exp = CURRENCY_EXPONENT.get(currency, 2)
    quantum = Decimal(1).scaleb(-exp)
    return int((amount.quantize(quantum, rounding=ROUND_HALF_UP) * (10**exp)).to_integral_value())


def is_exact(amount: Decimal, currency: str) -> bool:
    exp = CURRENCY_EXPONENT.get(currency, 2)
    return amount == amount.quantize(Decimal(1).scaleb(-exp))


def from_minor(minor: int, currency: str) -> Decimal:
    return Decimal(minor).scaleb(-CURRENCY_EXPONENT.get(currency, 2))


def money_value(amount: Decimal, currency: str) -> dict[str, object]:
    exp = CURRENCY_EXPONENT.get(currency, 2)
    q = amount.quantize(Decimal(1).scaleb(-exp), rounding=ROUND_HALF_UP)
    return {"amount": format(q, "f"), "minor": to_minor(amount, currency), "currency": currency}


def format_money(minor: int, currency: str) -> str:
    return f"{from_minor(minor, currency):,.{CURRENCY_EXPONENT.get(currency, 2)}f} {currency}"


def multiply_to_minor(quantity: Decimal, unit_minor: int, currency: str) -> int:
    """quantity x unit price, rounded half-up to the currency's minor unit."""
    return to_minor(quantity * from_minor(unit_minor, currency), currency)
