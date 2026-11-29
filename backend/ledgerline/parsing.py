"""Turn the strings the model copies off the page into Python values."""
from __future__ import annotations

import re
from datetime import date

from dateutil import parser as dateparser

# 03/04/2026, 03-04-2026, 03.04.2026, 03/04/26 (day and month as digits) or 2026-04-03 (ISO)
_NUMERIC_DATE = re.compile(r"(\d{1,2})\s*([./-])\s*(\d{1,2})\s*\2\s*(\d{4}|\d{2})")
_ISO_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")


def parse_amount(value) -> float | None:
    """'₹ 1,23,456.00' -> 123456.0"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).replace("₹", "").replace("INR", "").replace(",", "").strip()
    return float(cleaned)


def parse_date(value, month_first: bool = False) -> date | None:
    """A printed document date (AP_POLICY s1).

    Indian vendors print day first (DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY); vendors whose country is US print month
    first, so the caller passes month_first for them. ISO (YYYY-MM-DD) is read as ISO either way. An impossible
    date raises ValueError: day and month are never swapped to make it fit.
    """
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if m := _ISO_DATE.fullmatch(text):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := _NUMERIC_DATE.fullmatch(text):
        first, second, year = int(m[1]), int(m[3]), m[4]
        day, month = (second, first) if month_first else (first, second)
        return date(int(year) + 2000 if len(year) == 2 else int(year), month, day)
    # A month written as a word ("3 April 2026", "Apr 3, 2026") is unambiguous.
    return dateparser.parse(text, dayfirst=not month_first).date()
