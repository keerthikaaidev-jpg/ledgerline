"""AP_POLICY v3.2 section 1 definitions, as code.

Every comparison that decides routing (duplicate, vendor lookup) goes through these functions, so the
policy's definitions live in exactly one place. Pure functions: no I/O, no model, no database.
"""
from __future__ import annotations

import re
from datetime import date

# "Uppercase, with spaces and the characters / - # . removed. Leading zeros are significant."
_INVOICE_NUMBER_DROP = re.compile(r"[\s/\-#.]")
# "compared case-insensitively and ignoring spaces and punctuation"
_NAME_DROP = re.compile(r"[\W_]+")


def normalize_invoice_number(number: str | None) -> str | None:
    """'SIS / 26-27 / 0018' -> 'SIS26270018'. Leading zeros are kept."""
    if number is None:
        return None
    cleaned = _INVOICE_NUMBER_DROP.sub("", str(number)).upper()
    return cleaned or None


def normalize_name(name: str | None) -> str | None:
    """'Orbit Tools Pvt. Ltd.' and 'ORBIT TOOLS PVT LTD' -> 'orbittoolspvtltd'."""
    if name is None:
        return None
    cleaned = _NAME_DROP.sub("", str(name).casefold())
    return cleaned or None


def normalize_gstin(gstin: str | None) -> str | None:
    """Uppercase with whitespace removed. Says nothing about validity (see validation.is_valid_gstin)."""
    if gstin is None:
        return None
    cleaned = re.sub(r"\s+", "", str(gstin)).upper()
    return cleaned or None


def is_domestic(currency: str | None) -> bool:
    """A document in INR is domestic; any other currency is foreign. Missing currency is treated as INR,
    which is the stricter reading: a domestic document must then show a valid GSTIN."""
    return (currency or "INR").strip().upper() == "INR"


def supplier_key(currency: str | None, gstin: str | None, name: str | None) -> str | None:
    """Domestic: the GSTIN. Foreign: the cleaned legal name. None when the document doesn't show it.

    The prefix keeps the two kinds of key from ever colliding.
    """
    if is_domestic(currency):
        g = normalize_gstin(gstin)
        return f"GSTIN:{g}" if g else None
    n = normalize_name(name)
    return f"NAME:{n}" if n else None


def financial_year(d: date | None) -> str | None:
    """1 April to 31 March. 2026-04-03 -> '2026-27'; 2026-03-31 -> '2025-26'."""
    if d is None:
        return None
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"
