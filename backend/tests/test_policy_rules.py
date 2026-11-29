"""B4: the remaining AP_POLICY rules in code: credit_note, foreign_currency, vendor_new (s3) and required
approvals (s4.1). Until now these were raised only when the model happened to notice them."""
import json
from datetime import date, timedelta

import pytest

from ledgerline.config import get_settings
from ledgerline.llm.fake import FakeClient
from ledgerline.models import Invoice
from ledgerline.pipeline import process_document
from ledgerline.validation import (
    check_foreign_currency,
    check_vendor_new,
    find_vendor,
    is_credit_note_document,
    required_approvals,
)

DATA = get_settings().data_dir
LABELS = {
    row["document_id"]: row
    for row in map(json.loads, (DATA / "ground_truth" / "dev.jsonl").read_text(encoding="utf-8").splitlines())
}


def doc_text(document_id: str) -> str:
    return (DATA / "invoices" / "dev" / LABELS[document_id]["filename"]).read_text(encoding="utf-8")


@pytest.fixture
def run(conn, ref, monkeypatch):
    """Process a dev document; the model returns its correct fields but says no review is needed."""
    def _run(document_id, **overrides):
        reply = json.dumps(dict(LABELS[document_id]["expected"], review_reasons=[], **overrides))
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda: FakeClient([reply, reply]))
        return process_document(conn, ref, doc_text(document_id), document_id)
    return _run


def make_invoice(**kw) -> Invoice:
    base = {"document_type": "invoice", "supplier_name": None, "supplier_gstin": "27AAKCS4821M1ZW",
            "invoice_number": "X/1", "invoice_date": date(2026, 4, 25), "currency": "INR", "subtotal": None,
            "cgst": 0.0, "sgst": 0.0, "igst": 0.0, "round_off": 0.0, "total": 1000.0, "bank_account": None,
            "ifsc": None, "po_number": None, "notes": None, "line_items": []}
    base.update(kw)
    return Invoice(**base)


# ---- credit_note: detected from the document, not only from the model's label -----------------------

def test_e_invoice_crn_is_a_credit_note_even_if_the_model_says_invoice(run):
    # dev_007: e-invoice JSON with DocDtls.Typ = CRN. The model mislabels it "invoice".
    inv = run("dev_007", document_type="invoice")
    assert inv["document_type"] == "credit_note"
    assert "credit_note" in inv["review_reasons"]
    assert inv["required_approvals"] == 0


@pytest.mark.parametrize("text", [
    "CREDIT NOTE\nCredit Note No: CN/26-27/004\nAgainst invoice SIS/26-27/0042",
    "        CREDIT NOTE (ORIGINAL FOR RECIPIENT)\nNo. CN-12",
    "Tax Credit Note\nNo. CN-12",
    "Subject: Credit Note CN/12 - Sitara Industrial Supplies\nFrom: a@b.example\n\nDear team,",
    '{"DocDtls": {"Typ": "CRN", "No": "CN/1"}}',
])
def test_documents_titled_credit_note_are_detected(text):
    assert is_credit_note_document(text)


@pytest.mark.parametrize("text", [
    "TAX INVOICE\nInvoice No: SIS/26-27/0042\nRemarks: balance adjusted against credit note CN/5",
    '{"DocDtls": {"Typ": "INV", "No": "KT/2026/118"}}',
    "TAX INVOICE\nTerms: any credit note must quote this invoice number",
])
def test_invoices_that_mention_credit_notes_are_not_credit_notes(text):
    assert not is_credit_note_document(text)


@pytest.mark.parametrize("document_id", sorted(LABELS))
def test_only_dev_007_is_a_credit_note_in_the_dev_set(document_id):
    assert is_credit_note_document(doc_text(document_id)) == (document_id == "dev_007")


def test_model_calling_an_invoice_a_credit_note_still_goes_to_review(run):
    # Mislabelling to dodge the duplicate check doesn't help: credit notes always need review and can't be paid.
    inv = run("dev_015", document_type="credit_note")
    assert "credit_note" in inv["review_reasons"]
    assert inv["required_approvals"] == 0


# ---- foreign_currency -------------------------------------------------------------------------------

def test_foreign_currency_is_flagged_by_code(run):
    inv = run("dev_014")  # CloudNimbus, USD 1,298.00
    assert "foreign_currency" in inv["review_reasons"]
    assert inv["reason_sources"]["foreign_currency"] == ["code"]


@pytest.mark.parametrize("currency, flagged", [("INR", False), ("inr", False), ("USD", True), ("EUR", True)])
def test_foreign_currency_rule(currency, flagged):
    assert check_foreign_currency(make_invoice(currency=currency)) == (["foreign_currency"] if flagged else [])


# ---- vendor_new: onboarded fewer than 90 days before the document date --------------------------------

@pytest.fixture
def sitara(ref):
    return find_vendor(ref, "INR", "27AAKCS4821M1ZW", None)  # onboarded 2023-02-10


@pytest.mark.parametrize("days_after, flagged", [(0, True), (1, True), (89, True), (90, False), (365, False)])
def test_vendor_new_boundary(sitara, days_after, flagged):
    doc_date = date.fromisoformat(sitara["onboarded_on"]) + timedelta(days=days_after)
    assert check_vendor_new(make_invoice(invoice_date=doc_date), sitara) == (["vendor_new"] if flagged else [])


def test_document_dated_before_onboarding_is_vendor_new(sitara):
    doc_date = date.fromisoformat(sitara["onboarded_on"]) - timedelta(days=10)
    assert check_vendor_new(make_invoice(invoice_date=doc_date), sitara) == ["vendor_new"]


def test_unknown_vendor_is_not_vendor_new():
    assert check_vendor_new(make_invoice(), None) == []


@pytest.mark.parametrize("document_id", ["dev_011", "dev_012"])
def test_recently_onboarded_vendors_are_flagged_by_code(run, document_id):
    # dev_011 Shakti (onboarded 2026-03-20, invoice 2026-04-12: 23 days); dev_012 Zenith (2026-04-01 -> 19 days)
    inv = run(document_id)
    assert "code" in inv["reason_sources"]["vendor_new"]


def test_missing_invoice_date_is_processing_error(run):
    # Without a date, neither the FY (duplicates) nor vendor_new can be checked.
    inv = run("dev_001", invoice_date=None)
    assert "processing_error" in inv["review_reasons"]


# ---- s4.1 required approvals --------------------------------------------------------------------------

@pytest.mark.parametrize("kw, expected", [
    ({"total": 499999.99}, 1),
    ({"total": 500000.00}, 2),                       # "Rs 5,00,000.00 or more": dev_017 is exactly 5 lakh
    ({"total": 1250000.00}, 2),
    ({"currency": "USD", "total": 1298.00}, 2),       # foreign currency: always 2
    ({"document_type": "credit_note", "total": 900000.00}, 0),  # credit notes can't be approved for payment
    ({"total": None}, 2),                             # unknown total: the stricter count
])
def test_required_approvals(kw, expected):
    assert required_approvals(make_invoice(**kw)) == expected


def test_exactly_five_lakh_needs_two_approvals_end_to_end(run):
    assert run("dev_017")["required_approvals"] == 2


def test_foreign_invoice_needs_two_approvals_end_to_end(run):
    assert run("dev_014")["required_approvals"] == 2


@pytest.mark.parametrize("document_id", sorted(LABELS))
def test_required_approvals_match_every_dev_label(run, document_id):
    assert run(document_id)["required_approvals"] == LABELS[document_id]["expected"]["required_approvals"]
