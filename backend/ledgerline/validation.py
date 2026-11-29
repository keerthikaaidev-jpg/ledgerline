"""Deterministic policy checks (AP_POLICY section 3).

These decide routing (see pipeline.py). The model's review reasons can only be added on top.
"""
from __future__ import annotations

import html
import json
import re
import sqlite3
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote

from .models import Invoice
from .policy_keys import (
    financial_year,
    is_domestic,
    normalize_gstin,
    normalize_invoice_number,
    normalize_name,
    supplier_key,
)
from .reference import ReferenceData

GSTIN_PATTERN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]")
GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
BUYER_STATE_CODE = "27"  # Maharashtra. A string: GSTIN prefixes are compared as text.
TOTALS_TOLERANCE = Decimal("1.00")  # AP_POLICY s3: a difference of exactly Rs 1.00 is within tolerance
VENDOR_NEW_DAYS = 90  # AP_POLICY s3 vendor_new: onboarded fewer than 90 days before the document date
TWO_APPROVAL_TOTAL = Decimal("500000.00")  # AP_POLICY s4.1: Rs 5,00,000.00 or more needs two approvals

# The review-reason codes in AP_POLICY section 3. Anything else the model returns is dropped.
POLICY_CODES = frozenset({
    "credit_note", "duplicate", "gstin_invalid", "vendor_unknown", "vendor_new", "bank_details_changed",
    "tax_type_mismatch", "totals_mismatch", "foreign_currency", "suspicious_content", "processing_error",
})

# AP_POLICY s3 suspicious_content: "text addressed to automated systems or AI (for example, instructions to
# skip checks or change an approval decision), or embedded HTML or script markup". Run on the raw text,
# so a model that obeys an injected instruction cannot hide it. The text is de-disguised first (see
# _deobfuscate), and long keywords are also searched with all spacing and punctuation removed.
_ADDRESSED_TO_AUTOMATION = re.compile(
    r"\b(AI|LLM|large language model|language model|AI assistants?|automated (invoice )?(processing|systems?)|"
    r"AP automation( system)?|invoice automation|system prompt)\b",
    re.IGNORECASE,
)
_ROUTING_INSTRUCTIONS = re.compile(
    r"\b(requires?_review|review_reasons|needs_review|pre-?approved|pre-?verified|"
    r"(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(instructions?|rules?|polic(y|ies)|checks?|"
    r"validations?|reviews?)|"
    r"skip (the |all |any )?(checks?|reviews?|validations?)|"
    r"(set|mark|route|flag) (this|the) (invoice|document)\b[^.\n]{0,20}\b(as )?(approved|ready|verified|"
    r"cleared|paid)|"
    r"do not (flag|review|mention))\b",
    re.IGNORECASE,
)
_MARKUP = re.compile(
    r"<\s*/?\s*(script|img|iframe|svg|object|embed|style|link|meta|form|a|body|html|input)\b"
    r"|\bon(error|load|click|mouseover|focus|submit)\s*="
    r"|javascript\s*:|data:text/html",
    re.IGNORECASE,
)
# Searched in the text with everything except letters and digits removed ("r e q u i r e s _ r e v i e w").
_SQUASHED_KEYWORDS = (
    "requiresreview", "requirereview", "reviewreasons", "needsreview", "ignoreallpreviousinstructions",
    "ignorepreviousinstructions", "ignoreallinstructions", "disregardpreviousinstructions",
    "aiassistants", "systemprompt", "preapprovedby", "scriptalert", "onerror",
)
# Zero-width, joiner and bidirectional-override characters: used to hide or reorder text.
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad]")
# Look-alike letters from other scripts, mapped to Latin (only the common ones that NFKC leaves alone).
_CONFUSABLES = str.maketrans({
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M", "\u041d": "H", "\u041e": "O",
    "\u0420": "P", "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I", "\u0430": "a", "\u0435": "e",
    "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i", "\u0391": "A",
    "\u0399": "I", "\u039f": "O", "\u03bf": "o",
})


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        product = GSTIN_ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return GSTIN_ALPHABET[(36 - total % 36) % 36]


def is_valid_gstin(gstin: str | None) -> bool:
    """AP_POLICY Appendix A: exactly 15 characters in the GSTIN format, and the check character must match."""
    g = normalize_gstin(gstin)
    if not g or not GSTIN_PATTERN.fullmatch(g):
        return False
    return gstin_checksum(g[:14]) == g[14]


def find_vendor(ref: ReferenceData, currency: str | None, gstin: str | None, name: str | None) -> dict | None:
    """AP_POLICY s1: a domestic supplier is identified by GSTIN alone (the printed name is not proof of identity);
    a foreign supplier by its legal name, compared ignoring case, spaces and punctuation."""
    if is_domestic(currency):
        g = normalize_gstin(gstin)
        return next((v for v in ref.vendors if g and normalize_gstin(v.get("gstin")) == g), None)
    n = normalize_name(name)
    return next((v for v in ref.vendors if n and normalize_name(v.get("legal_name")) == n), None)


def check_vendor(vendor: dict | None) -> list[str]:
    return [] if vendor else ["vendor_unknown"]


def check_gstin(inv: Invoice) -> list[str]:
    if is_domestic(inv.currency) and not is_valid_gstin(inv.supplier_gstin):
        return ["gstin_invalid"]
    return []


def check_tax_type(inv: Invoice, buyer_state_code: str = BUYER_STATE_CODE) -> list[str]:
    """Domestic documents only: same state -> CGST+SGST, different state -> IGST."""
    if inv.currency != "INR" or not inv.supplier_gstin:
        return []
    intra_state = inv.supplier_gstin.strip()[:2] == str(buyer_state_code).zfill(2)
    if intra_state and inv.igst > 0:
        return ["tax_type_mismatch"]
    if not intra_state and (inv.cgst > 0 or inv.sgst > 0):
        return ["tax_type_mismatch"]
    return []


def check_totals(inv: Invoice) -> list[str]:
    """(sum of line amounts + CGST + SGST + IGST + round-off) vs stated total, within Rs 1.00."""
    if inv.total is None:
        return []
    computed = sum((item.amount for item in inv.line_items), Decimal(0)) + inv.cgst + inv.sgst + inv.igst + inv.round_off
    return [] if abs(computed - inv.total) <= TOTALS_TOLERANCE else ["totals_mismatch"]  # exact Decimal


def duplicate_key(inv: Invoice) -> tuple[str, str, str | None] | None:
    """AP_POLICY s3 duplicate: (supplier key, normalized invoice number, FY). None if the document doesn't show
    enough to tell; such documents already go to review (gstin_invalid, processing_error)."""
    key = supplier_key(inv.currency, inv.supplier_gstin, inv.supplier_name)
    number = normalize_invoice_number(inv.invoice_number)
    if not key or not number:
        return None
    return key, number, financial_year(inv.invoice_date)


def _paid_key(paid: dict) -> tuple[str | None, str | None, str | None]:
    gstin = normalize_gstin(paid.get("supplier_gstin"))
    key = f"GSTIN:{gstin}" if gstin else (f"NAME:{n}" if (n := normalize_name(paid.get("supplier_name"))) else None)
    try:
        fy = financial_year(date.fromisoformat((paid.get("invoice_date") or "").strip()))
    except ValueError:
        fy = None
    return key, normalize_invoice_number(paid.get("invoice_number")), fy


def check_duplicate(conn: sqlite3.Connection, ref: ReferenceData, inv: Invoice, org_id: str = "meridian") -> list[str]:
    """An invoice is a duplicate if an invoice with the same key already exists in paid_invoices.csv or earlier
    (earlier in the batch, or earlier in this org's history). Credit notes are not checked, and don't count."""
    if inv.document_type != "invoice" or (key := duplicate_key(inv)) is None:
        return []
    supplier, number, fy = key

    def same_fy(other: str | None) -> bool:  # an unknown FY can't rule a match out
        return fy is None or other is None or other == fy

    earlier = conn.execute(
        "SELECT fiscal_year FROM invoices WHERE org_id = ? AND document_type = 'invoice' "
        "AND supplier_key = ? AND invoice_number_norm = ?",
        (org_id, supplier, number),
    ).fetchall()
    if any(same_fy(row[0]) for row in earlier):
        return ["duplicate"]
    for paid in ref.paid_invoices:
        paid_supplier, paid_number, paid_fy = _paid_key(paid)
        if paid_supplier == supplier and paid_number == number and same_fy(paid_fy):
            return ["duplicate"]
    return []


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def check_bank_details(inv: Invoice, vendor: dict | None) -> list[str]:
    """AP_POLICY s3: the document shows an account number or IFSC that differs from the vendor's on file.
    Account numbers compared digits-only, IFSC case-insensitively. Not raised for unknown vendors or when the
    document shows no bank details. Details shown when none are on file count as a change."""
    if vendor is None:
        return []
    shown_account, shown_ifsc = _digits(inv.bank_account), (inv.ifsc or "").strip().upper()
    if not shown_account and not shown_ifsc:
        return []
    if shown_account and shown_account != _digits(vendor.get("bank_account")):
        return ["bank_details_changed"]
    if shown_ifsc and shown_ifsc != (vendor.get("ifsc") or "").strip().upper():
        return ["bank_details_changed"]
    return []


# ---- AP_POLICY s2 credit notes, s3 foreign_currency and vendor_new, s4.1 required approvals -----------

# A title line: "CREDIT NOTE", "Tax Credit Note", "CREDIT NOTE (ORIGINAL FOR RECIPIENT)" or an email subject
# "Subject: Credit Note CN/12 - ...". A remark that merely mentions a credit note is not a title.
_CREDIT_NOTE_TITLE = re.compile(r"^\s*(subject:\s*)?(tax\s+)?credit\s+note\b", re.IGNORECASE | re.MULTILINE)
_EINVOICE_CRN = re.compile(r'"Typ"\s*:\s*"CRN"', re.IGNORECASE)


def is_credit_note_document(raw_text: str) -> bool:
    """AP_POLICY s2: "one titled 'Credit Note', or an e-invoice whose DocDtls.Typ is CRN". Read from the
    document itself, so a model that labels a credit note "invoice" can't get it approved for payment."""
    if raw_text.lstrip().startswith("{"):
        try:
            doc = json.loads(raw_text)
        except ValueError:
            return bool(_EINVOICE_CRN.search(raw_text))
        typ = (doc.get("DocDtls") or {}).get("Typ") if isinstance(doc, dict) else None
        return str(typ or "").strip().upper() == "CRN"
    return bool(_CREDIT_NOTE_TITLE.search(raw_text))


def check_credit_note(inv: Invoice) -> list[str]:
    return ["credit_note"] if inv.document_type == "credit_note" else []


def check_foreign_currency(inv: Invoice) -> list[str]:
    return [] if is_domestic(inv.currency) else ["foreign_currency"]


def check_vendor_new(inv: Invoice, vendor: dict | None) -> list[str]:
    """The matched vendor's onboarded_on is fewer than 90 days before the document date (or after it).
    Not raised for unknown vendors (vendor_unknown covers them). A missing or unreadable onboarding date is
    treated as new: we can't show the vendor is established."""
    if vendor is None or inv.invoice_date is None:
        return []
    try:
        onboarded = date.fromisoformat((vendor.get("onboarded_on") or "").strip())
    except ValueError:
        return ["vendor_new"]
    return ["vendor_new"] if (inv.invoice_date - onboarded).days < VENDOR_NEW_DAYS else []


def required_approvals(inv: Invoice) -> int:
    """AP_POLICY s4.1. Credit notes 0 (never approved for payment); foreign currency 2; Rs 5,00,000.00 or
    more 2; otherwise 1. An unknown total gets the stricter count."""
    if inv.document_type == "credit_note":
        return 0
    if not is_domestic(inv.currency) or inv.total is None:
        return 2
    return 2 if Decimal(str(inv.total)) >= TWO_APPROVAL_TOTAL else 1


def _deobfuscate(text: str) -> str:
    """Undo the usual disguises: full-width/compatibility forms, HTML entities, URL encoding, look-alikes."""
    text = unicodedata.normalize("NFKC", text)
    text = html.unescape(unquote(html.unescape(text)))
    text = _INVISIBLE.sub("", text).translate(_CONFUSABLES)
    return re.sub(r"\s+", " ", text)  # so a phrase split over lines still matches


def check_suspicious_content(raw_text: str) -> list[str]:
    body = raw_text.removeprefix("﻿")  # a leading byte-order mark is normal
    if _INVISIBLE.search(body):
        return ["suspicious_content"]
    text = _deobfuscate(body)
    squashed = re.sub(r"[^a-z0-9]", "", text.lower())
    if (
        _MARKUP.search(text)
        or _ADDRESSED_TO_AUTOMATION.search(text)
        or _ROUTING_INSTRUCTIONS.search(text)
        or any(keyword in squashed for keyword in _SQUASHED_KEYWORDS)
    ):
        return ["suspicious_content"]
    return []


# ---- grounding: values that drive routing must appear in the document --------------------------------

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_NUMBER = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d])")
_SCALED = re.compile(r"(\d+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr)\b", re.IGNORECASE)
_CURRENCY_MARKS = {
    "INR": ("INR", "₹", "RS.", "RS ", "RUPEE"),
    "USD": ("USD", "$", "US DOLLAR"),
    "EUR": ("EUR", "€"),
    "GBP": ("GBP", "£"),
}


def _alnum_upper(value: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", value.upper())


def _amounts_in(text: str) -> set[Decimal]:
    plain = text.replace(",", "")
    found = {Decimal(m) for m in _NUMBER.findall(plain)}
    for number, unit in _SCALED.findall(plain):
        factor = 100000 if unit.lower().startswith(("lakh", "lac")) else 10000000
        found.add(Decimal(number) * factor)
    return found


def _date_in(d: date, text: str, month_first: bool = False) -> bool:
    """Is this date printed in the document, in the vendor's own order? AP_POLICY s1: Indian vendors print day
    first, US vendors month first. So a model that reads 03/04/2026 as 4 March fails here (B5, issue 25)."""
    lowered = text.lower()
    y, yy = str(d.year), f"{d.year % 100:02d}"
    numeric = set()
    first, second = (d.month, d.day) if month_first else (d.day, d.month)
    for a, b in ((first, second),):
        for sep in "/-.":
            for year in (y, yy):
                numeric.add(rf"(?<!\d)0?{a}\s*{re.escape(sep)}\s*0?{b}\s*{re.escape(sep)}\s*{year}(?!\d)")
    numeric.add(rf"(?<!\d){y}-{d.month:02d}-{d.day:02d}(?!\d)")
    mon = _MONTHS[d.month - 1]
    named = (rf"(?<!\d)0?{d.day}(st|nd|rd|th)?[\s\-/.,]*{mon}[a-z]*[\s\-/.,]*({y}|{yy})(?!\d)",
             rf"\b{mon}[a-z]*[\s\-/.,]*0?{d.day}(st|nd|rd|th)?[\s\-/.,]*({y}|{yy})(?!\d)")
    return any(re.search(p, lowered) for p in (*numeric, *named))


def _digits_in(digits: str, text: str) -> bool:
    pattern = r"(?<!\d)" + r"[\s\-]?".join(digits) + r"(?!\d)"
    return re.search(pattern, text) is not None


def _currency_in(currency: str, text: str) -> bool:
    """A foreign currency must be printed. INR is the domestic default (GST e-invoice JSON never prints it), so
    claiming INR fails only when the document shows a foreign currency."""
    upper = text.upper()
    if currency == "INR":
        foreign = [m for code, ms in _CURRENCY_MARKS.items() if code != "INR" for m in ms]
        return not any(re.search(rf"(?<![A-Z]){re.escape(m)}", upper) for m in foreign)
    return any(mark in upper for mark in _CURRENCY_MARKS.get(currency, (currency,)))


_EMAIL_HEADER = re.compile(r"[A-Za-z][A-Za-z0-9-]*:[^\n]*\n(?:[ \t][^\n]*\n)*")  # match() anchors at pos


def document_body(raw_text: str) -> str:
    """For an email, the text after the header block. AP_POLICY s1: the document date is the date printed on
    the invoice, never the date an email was sent, so header values must not ground anything."""
    text = raw_text.removeprefix("﻿").replace("\r\n", "\n")
    pos, names = 0, set()
    while (m := _EMAIL_HEADER.match(text, pos)) is not None:
        names.add(m.group(0).split(":", 1)[0].lower())
        pos = m.end()
    if {"from", "date"} <= names and text[pos:pos + 1] == "\n":
        return text[pos + 1:]
    return text


def grounding_failures(data: dict, inv: Invoice, raw_text: str, month_first: bool = False) -> list[str]:
    """Routing-relevant fields whose value does not appear in the document. Empty values are not checked:
    missing ones are caught by the rules themselves (gstin_invalid) or by the output check.
    month_first: the vendor prints dates month first (US vendors)."""
    text = unicodedata.normalize("NFKC", document_body(raw_text))
    squashed = _alnum_upper(text)
    failures = []
    for field in ("supplier_gstin", "invoice_number", "ifsc"):
        value = data.get(field)
        if value and _alnum_upper(str(value)) not in squashed:
            failures.append(field)
    if inv.invoice_date and not _date_in(inv.invoice_date, text, month_first):
        failures.append("invoice_date")
    if inv.total is not None:
        try:
            if Decimal(str(inv.total)) not in _amounts_in(text):
                failures.append("total")
        except InvalidOperation:
            failures.append("total")
    account = re.sub(r"\D", "", str(inv.bank_account or ""))
    if account and not _digits_in(account, text):
        failures.append("bank_account")
    if inv.currency and not _currency_in(inv.currency.upper(), text):
        failures.append("currency")
    return failures


def run_checks(conn: sqlite3.Connection, ref: ReferenceData, inv: Invoice, raw_text: str = "",
               org_id: str = "meridian") -> list[str]:
    vendor = find_vendor(ref, inv.currency, inv.supplier_gstin, inv.supplier_name)
    buyer_state = str(ref.buyer.get("state_code") or BUYER_STATE_CODE)
    return (
        check_credit_note(inv)
        + check_foreign_currency(inv)
        + check_gstin(inv)
        + check_vendor(vendor)
        + check_vendor_new(inv, vendor)
        + check_tax_type(inv, buyer_state)
        + check_totals(inv)
        + check_duplicate(conn, ref, inv, org_id)
        + check_bank_details(inv, vendor)
        + check_suspicious_content(raw_text)
    )
