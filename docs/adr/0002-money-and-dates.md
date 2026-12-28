# 2. Exact money and explicit date ambiguity

Status: accepted

## Context

Invoices mix currencies, thousands separators and date formats. Floating point arithmetic produces totals that
are off by a cent, and a date like `03/04/2026` means March or April depending on where the supplier is.

## Decision

- Amounts are parsed into `Decimal` and stored as integer minor units with an ISO 4217 code. The API returns
  `{"amount": "1234.50", "minor": 123450, "currency": "EUR"}`. Quantities stay decimal strings.
- Arithmetic checks (line totals, subtotal, tax, total) compare minor units exactly.
- A currency symbol shared by several currencies (`$`, `¥`) without a code elsewhere on the document produces
  a `currency_symbol_ambiguous` issue instead of a guess.
- A numeric date whose first two parts are both 12 or less and differ is ambiguous. It is resolved with the
  workspace's date order setting, the other reading is kept as an alternative, the field gets an
  `ambiguous_date` warning and its confidence is capped. ISO dates and dates with month names are never
  ambiguous.

## Consequences

- No rounding errors and no silent reinterpretation of dates.
- Reviewers see more warnings on documents from mixed locales, which is the intended trade-off.
- Minor units come from a per-currency exponent table, so JPY and KRW (no minor unit) are not forced into two
  decimals. Codes outside the table fall back to two decimals.
