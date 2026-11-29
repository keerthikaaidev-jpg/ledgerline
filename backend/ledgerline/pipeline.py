"""Process one document end to end: extract -> normalise -> check -> route -> persist.

Routing is decided by code. Review reasons = what the deterministic checks find, plus any valid policy
codes the model suggests. The model can add a reason; it can never remove one.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from . import db
from .extraction import ModelOutputError, extract
from .llm.pricing import cost_usd
from .models import Invoice, LineItem
from .parsing import money_str, parse_date, parse_money, parse_quantity, to_paise
from .reference import ReferenceData
from .validation import (
    POLICY_CODES,
    check_suspicious_content,
    duplicate_key,
    find_vendor,
    grounding_failures,
    is_credit_note_document,
    required_approvals,
    run_checks,
)

log = logging.getLogger("ledgerline.pipeline")
ZERO = Decimal(0)


def vendor_prints_month_first(ref: ReferenceData, data: dict) -> bool:
    """AP_POLICY s1: vendors whose country in the vendor master is US print dates month first."""
    vendor = find_vendor(ref, data.get("currency") or "INR", data.get("supplier_gstin"), data.get("supplier_name"))
    return (vendor or {}).get("country", "").strip().upper() == "US"


def normalize(data: dict, month_first: bool = False) -> Invoice:
    """month_first: the vendor prints dates month first (AP_POLICY s1: vendors whose country is US).
    Amounts become exact Decimals; a value that isn't an amount raises ValueError (-> processing_error)."""
    items = [
        LineItem(
            description=str(item.get("description", "")),
            quantity=parse_quantity(item.get("quantity")),
            unit_price=parse_money(item.get("unit_price")),
            amount=parse_money(item.get("amount")) or ZERO,
        )
        for item in data.get("line_items") or []
    ]
    return Invoice(
        document_type=data.get("document_type") or "invoice",
        supplier_name=data.get("supplier_name"),
        supplier_gstin=data.get("supplier_gstin"),
        invoice_number=data.get("invoice_number"),
        invoice_date=parse_date(data.get("invoice_date"), month_first),
        currency=data.get("currency") or "INR",
        subtotal=parse_money(data.get("subtotal")),
        cgst=parse_money(data.get("cgst")) or ZERO,
        sgst=parse_money(data.get("sgst")) or ZERO,
        igst=parse_money(data.get("igst")) or ZERO,
        round_off=parse_money(data.get("round_off")) or ZERO,
        total=parse_money(data.get("total")),
        bank_account=data.get("bank_account"),
        ifsc=data.get("ifsc"),
        po_number=data.get("po_number"),
        notes=data.get("notes"),
        line_items=items,
    )


def line_items_for_storage(inv: Invoice) -> list[dict]:
    """Exact strings, as OUTPUT_CONTRACT shows them: quantity "12", unit_price "1450.00", amount "17400.00"."""
    return [
        {
            "description": item.description,
            "quantity": None if item.quantity is None else format(item.quantity.normalize(), "f"),  # 2000 not 2E+3
            "unit_price": money_str(item.unit_price),
            "amount": money_str(item.amount),
        }
        for item in inv.line_items
    ]


def route(code_reasons: list[str], model_reasons: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Union of code and (valid) model reasons, and who raised each one."""
    code = set(code_reasons)
    model = {r for r in model_reasons if r in POLICY_CODES}
    reasons = sorted(code | model)
    sources = {r: [s for s, found in (("code", code), ("model", model)) if r in found] for r in reasons}
    return reasons, sources


@dataclass
class _Attempt:
    data: dict
    inv: Invoice
    code_reasons: list[str]
    warnings: list[str]
    responses: list
    failed: bool  # unusable output, an error, or a value not found in the document


def _attempt(conn: sqlite3.Connection, ref: ReferenceData, raw_text: str, document_id: str, org_id: str,
             model: str | None) -> _Attempt:
    """One extraction with one model, then every check. Never raises."""
    try:
        data, responses = extract(raw_text, ref, model=model) if model else extract(raw_text, ref)
    except ModelOutputError as exc:
        log.warning("[%s] %s -> processing_error", document_id, exc)
        return _Attempt({}, normalize({}), ["processing_error"] + check_suspicious_content(raw_text),
                        [f"model output unusable: {exc}"], exc.responses, failed=True)
    except Exception as exc:  # e.g. an unpriced escalation model: still never lose the document
        log.exception("[%s] extraction failed -> processing_error", document_id)
        return _Attempt({}, normalize({}), ["processing_error"] + check_suspicious_content(raw_text),
                        [f"processing failed: {type(exc).__name__}: {exc}"], [], failed=True)
    try:
        month_first = vendor_prints_month_first(ref, data)
        inv = normalize(data, month_first=month_first)
        if is_credit_note_document(raw_text):  # AP_POLICY s2: the document decides, not the model's label
            inv.document_type = "credit_note"
        code_reasons = run_checks(conn, ref, inv, raw_text, org_id)
        ungrounded = grounding_failures(data, inv, raw_text, month_first=month_first)
    except Exception as exc:  # a bad value or a bug in a check must not lose the document
        log.exception("[%s] processing failed -> processing_error", document_id)
        return _Attempt(data, normalize({}), ["processing_error"] + check_suspicious_content(raw_text),
                        [f"processing failed: {type(exc).__name__}: {exc}"], responses, failed=True)
    if ungrounded:
        log.warning("[%s] extracted values not found in the document: %s", document_id, ungrounded)
        return _Attempt(data, inv, [*code_reasons, "processing_error"],
                        [f"not found in document: {field}" for field in ungrounded], responses, failed=True)
    return _Attempt(data, inv, code_reasons, [], responses, failed=False)


def process_document(
    conn: sqlite3.Connection,
    ref: ReferenceData,
    raw_text: str,
    document_id: str,
    org_id: str = "meridian",
    filename: str | None = None,
) -> dict:
    # AP_POLICY s3 processing_error: never skipped or dropped. Every attempt stores the document, sends it to review
    # on failure, and records the LLM calls it made. A failed attempt is retried once on LEDGERLINE_ESCALATION_MODEL.
    attempt = _attempt(conn, ref, raw_text, document_id, org_id, model=None)
    responses = attempt.responses
    escalation = os.getenv("LEDGERLINE_ESCALATION_MODEL", "").strip()
    if attempt.failed and escalation:
        log.warning("[%s] escalating to %s: %s", document_id, escalation, attempt.warnings)
        attempt = _attempt(conn, ref, raw_text, document_id, org_id, model=escalation)
        responses = responses + attempt.responses
    data, inv, code_reasons, warnings = attempt.data, attempt.inv, attempt.code_reasons, attempt.warnings

    model_reasons = [str(r) for r in (data.get("review_reasons") or [])]
    review_reasons, reason_sources = route(code_reasons, model_reasons)
    needs_review = bool(review_reasons)
    approvals_needed = required_approvals(inv)
    status = "needs_review" if needs_review else "ready_for_approval"

    log.info("[%s] code=%s model=%s -> %s %s", document_id, sorted(set(code_reasons)), model_reasons,
             status, review_reasons)
    ignored_model = sorted(set(model_reasons) - POLICY_CODES)
    if ignored_model:
        log.warning("[%s] ignored unknown review codes from the model: %s", document_id, ignored_model)
    missed_by_model = sorted(set(code_reasons) - set(model_reasons))
    if missed_by_model:
        log.info("[%s] model missed %s (code caught them)", document_id, missed_by_model)

    supplier, number, fy = duplicate_key(inv) or (None, None, None)  # stored so later documents can match it
    money = [inv.subtotal, inv.cgst, inv.sgst, inv.igst, inv.round_off, inv.total]
    cur = conn.execute(
        """INSERT INTO invoices (org_id, document_id, filename, raw_text, document_type, supplier_name,
               supplier_gstin, invoice_number, invoice_date, currency, subtotal, cgst, sgst, igst, round_off,
               total, bank_account, ifsc, po_number, notes, line_items_json, warnings_json, needs_review,
               review_reasons_json, reason_sources_json, required_approvals, status, supplier_key,
               invoice_number_norm, fiscal_year, subtotal_paise, cgst_paise, sgst_paise, igst_paise,
               round_off_paise, total_paise)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                   ?, ?, ?, ?, ?, ?)""",
        (
            org_id, document_id, filename, raw_text, inv.document_type, inv.supplier_name, inv.supplier_gstin,
            inv.invoice_number, inv.invoice_date.isoformat() if inv.invoice_date else None, inv.currency,
            # REAL columns: a display copy for the UI. The exact amounts are the *_paise integers below.
            *[None if m is None else float(m) for m in money],
            inv.bank_account, inv.ifsc, inv.po_number, inv.notes, json.dumps(line_items_for_storage(inv)),
            json.dumps(sorted(set(code_reasons)) + warnings),
            int(needs_review), json.dumps(review_reasons), json.dumps(reason_sources), approvals_needed,
            status, supplier, number, fy,
            *[to_paise(m) for m in money],
        ),
    )
    invoice_id = cur.lastrowid
    for r in responses:
        conn.execute(
            "INSERT INTO llm_calls (invoice_id, document_id, model, input_tokens, output_tokens, cost_usd, "
            "latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (invoice_id, document_id, r.model, r.input_tokens, r.output_tokens,
             cost_usd(r.model, r.input_tokens, r.output_tokens), r.latency_ms),
        )
    conn.commit()
    return db.get_invoice(conn, invoice_id)
