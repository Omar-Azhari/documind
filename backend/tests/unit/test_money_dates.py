from decimal import Decimal

import pytest

from app.domain.dates import parse_date
from app.domain.money import (
    find_amounts,
    format_money,
    is_exact,
    money_value,
    multiply_to_minor,
    parse_decimal,
    to_minor,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,234.56", Decimal("1234.56")),
        ("1.234,56", Decimal("1234.56")),
        ("1'234.56", Decimal("1234.56")),
        ("12.50", Decimal("12.50")),
        ("1.234", Decimal("1234")),
        ("0,99", Decimal("0.99")),
        ("20,502.44", Decimal("20502.44")),
    ],
)
def test_parse_decimal_formats(raw: str, expected: Decimal) -> None:
    assert parse_decimal(raw) == expected


def test_minor_units_are_exact_and_currency_aware() -> None:
    assert to_minor(Decimal("18917.40"), "USD") == 1891740
    assert to_minor(Decimal("1200"), "JPY") == 1200
    assert is_exact(Decimal("1.005"), "USD") is False
    assert money_value(Decimal("4440.12"), "GBP") == {"amount": "4440.12", "minor": 444012, "currency": "GBP"}
    assert multiply_to_minor(Decimal("3"), 28500, "USD") == 85500
    assert format_money(2050244, "USD") == "20,502.44 USD"


def test_find_amounts_reads_codes_and_symbols() -> None:
    amounts = find_amounts("Order Total 2,968.00 USD")
    assert amounts and amounts[-1].amount == Decimal("2968.00") and amounts[-1].code_currency == "USD"
    euro = find_amounts("Gesamtbetrag 3.109,95 EUR")
    assert euro[-1].amount == Decimal("3109.95")


def test_dates_iso_and_written() -> None:
    assert parse_date("2026-05-31", "DMY").value.isoformat() == "2026-05-31"
    assert parse_date("May 31, 2026", "DMY").value.isoformat() == "2026-05-31"
    assert parse_date("31 May 2026", "MDY").value.isoformat() == "2026-05-31"


def test_numeric_dates_flag_ambiguity_and_follow_order() -> None:
    dmy = parse_date("03/04/2026", "DMY")
    mdy = parse_date("03/04/2026", "MDY")
    assert dmy.ambiguous and mdy.ambiguous
    assert dmy.value.isoformat() == "2026-04-03"
    assert mdy.value.isoformat() == "2026-03-04"
    unambiguous = parse_date("25/04/2026", "MDY")
    assert not unambiguous.ambiguous and unambiguous.value.isoformat() == "2026-04-25"
