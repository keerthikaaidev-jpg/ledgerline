"""Turn the strings the model copies off the page into Python values."""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from dateutil import parser as dateparser

# Currency marks printed next to an amount. Letter codes must stand alone, so the "rs" in "crores" survives.
_CURRENCY_MARK = re.compile(r"(?<![A-Za-z])(?:rs\.?|inr|usd|us\$|eur|gbp)(?![A-Za-z])|[₹$€£]", re.IGNORECASE)
_MONEY = re.compile(r"(?P<number>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>lakhs?|lacs?|crores?|cr)?\.?", re.IGNORECASE)
_LAKH, _CRORE = Decimal(100_000), Decimal(10_000_000)
_PAISA = Decimal("0.01")

# 03/04/2026, 03-04-2026, 03.04.2026, 03/04/26 (day and month as digits) or 2026-04-03 (ISO)
_NUMERIC_DATE = re.compile(r"(\d{1,2})\s*([./-])\s*(\d{1,2})\s*\2\s*(\d{4}|\d{2})")
_ISO_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")


def parse_money(value) -> Decimal | None:
    """An exact amount from what was printed (AP_POLICY s1).

    Accepts Indian digit grouping (1,23,456.78), the prefixes Rs / Rs. / INR / ₹ (and $ / USD for foreign
    documents), a "/-" suffix, lakh and crore, and a negative written -0.40 or (0.40). Anything else raises
    ValueError, so a value we can't read becomes a processing_error instead of a silent zero.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))  # the shortest exact text of the JSON number: 1789.2 stays 1789.2
    text = str(value).strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = _CURRENCY_MARK.sub(" ", text).replace("/-", "").replace(",", "").strip()
    match = _MONEY.fullmatch(text)
    if not match:
        raise ValueError(f"not an amount: {value!r}")
    amount = Decimal(match["number"])
    unit = (match["unit"] or "").lower()
    if unit:
        amount *= _CRORE if unit.startswith("cr") else _LAKH
    return -amount if negative else amount


def parse_quantity(value) -> Decimal | None:
    """A quantity, which may carry a unit ("12", "12 NOS", "2,000 kg"). It doesn't drive routing, so text we
    can't read is kept as unknown rather than failing the document."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    if isinstance(value, (int, float, Decimal)):
        return parse_money(value)
    match = re.match(r"\s*([+-]?\d[\d,]*(?:\.\d+)?)", str(value))
    return Decimal(match[1].replace(",", "")) if match else None


def money_str(amount: Decimal | None) -> str | None:
    """Two decimal places, as OUTPUT_CONTRACT requires: Decimal('120000.0') -> '120000.00'."""
    return None if amount is None else str(amount.quantize(_PAISA, rounding=ROUND_HALF_UP))


def to_paise(amount: Decimal | None) -> int | None:
    """Integer paise (Rs 1 = 100 paise), how money is stored (ARCHITECTURE.md)."""
    return None if amount is None else int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def from_paise(paise: int | None) -> Decimal | None:
    return None if paise is None else Decimal(int(paise)).scaleb(-2)


parse_amount = parse_money  # the starter's name, kept for existing callers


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
