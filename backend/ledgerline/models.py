"""In-memory representation of an extracted invoice.

Money is Decimal throughout (AP_POLICY s1: "Never store or compare them as binary floating point").
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class LineItem:
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal


@dataclass
class Invoice:
    document_type: str
    supplier_name: str | None
    supplier_gstin: str | None
    invoice_number: str | None
    invoice_date: date | None
    currency: str
    subtotal: Decimal | None
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    round_off: Decimal
    total: Decimal | None
    bank_account: str | None
    ifsc: str | None
    po_number: str | None
    notes: str | None
    line_items: list[LineItem] = field(default_factory=list)
