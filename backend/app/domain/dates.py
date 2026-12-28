"""Date parsing with explicit ambiguity.

Rule: a numeric date whose first two parts are both <= 12 and differ (e.g. 03/04/2026) is *ambiguous*. It is
resolved with the workspace's configured order (DMY or MDY), the alternative is kept, and the field gets an
`ambiguous_date` warning plus a confidence cap. ISO dates and dates with month names are never ambiguous.
Two-digit years are expanded to 20YY and flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

MONTHS = {
    m: i + 1
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ]
    )
}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

_ISO = re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b")
_NUMERIC = re.compile(r"\b(?P<a>\d{1,2})[/.\-](?P<b>\d{1,2})[/.\-](?P<y>\d{4}|\d{2})\b")
_DMY_NAME = re.compile(r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s\-]+(?P<mon>[A-Za-z]{3,9})\.?[\s\-,]+(?P<y>\d{4})\b")
_MDY_NAME = re.compile(r"\b(?P<mon>[A-Za-z]{3,9})\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y>\d{4})\b")


@dataclass
class DateParse:
    value: date | None
    raw: str
    pattern: str
    ambiguous: bool = False
    alternatives: list[str] = field(default_factory=list)
    two_digit_year: bool = False


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(text: str, date_order: str = "DMY") -> DateParse | None:
    """Return the first date found in `text`, or None."""
    if m := _ISO.search(text):
        v = _safe(int(m["y"]), int(m["m"]), int(m["d"]))
        if v:
            return DateParse(v, m.group(0), "iso")
    for rx, name in ((_DMY_NAME, "d-month-y"), (_MDY_NAME, "month-d-y")):
        if m := rx.search(text):
            mon = MONTHS.get(m["mon"].lower().rstrip("."))
            if mon:
                v = _safe(int(m["y"]), mon, int(m["d"]))
                if v:
                    return DateParse(v, m.group(0), name)
    if m := _NUMERIC.search(text):
        a, b, y_raw = int(m["a"]), int(m["b"]), m["y"]
        y = int(y_raw) + 2000 if len(y_raw) == 2 else int(y_raw)
        dmy, mdy = _safe(y, b, a), _safe(y, a, b)
        two = len(y_raw) == 2
        if dmy and mdy and dmy != mdy:
            chosen, other = (dmy, mdy) if date_order == "DMY" else (mdy, dmy)
            return DateParse(
                chosen,
                m.group(0),
                f"numeric-{date_order.lower()}",
                ambiguous=True,
                alternatives=[other.isoformat()],
                two_digit_year=two,
            )
        v = dmy or mdy
        if v:
            return DateParse(v, m.group(0), "numeric-unambiguous", two_digit_year=two)
    return None
