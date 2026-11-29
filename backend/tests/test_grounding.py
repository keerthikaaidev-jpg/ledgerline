"""B1 gap 1: values that drive routing must appear in the document itself.

The model can't remove a review reason (test_routing.py), but it could still report a value that isn't in the
document, for example the bank account on file instead of the new one. Grounding catches that.
"""
import json
from datetime import date

import pytest

from ledgerline.config import get_settings
from ledgerline.llm.fake import FakeClient
from ledgerline.models import Invoice
from ledgerline.pipeline import normalize, process_document, vendor_prints_month_first
from ledgerline.validation import grounding_failures

DATA = get_settings().data_dir
LABELS = {
    row["document_id"]: row
    for row in map(json.loads, (DATA / "ground_truth" / "dev.jsonl").read_text(encoding="utf-8").splitlines())
}


def doc_text(document_id: str) -> str:
    return (DATA / "invoices" / "dev" / LABELS[document_id]["filename"]).read_text(encoding="utf-8")


def expected(document_id: str, **overrides) -> dict:
    return dict(LABELS[document_id]["expected"], review_reasons=[], **overrides)


@pytest.fixture
def script(monkeypatch):
    def _script(*replies):
        client = FakeClient([json.dumps(r) for r in replies])
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda: client)
        return client
    return _script


def run(conn, ref, script, document_id, **overrides):
    reply = expected(document_id, **overrides)
    script(reply, reply)
    return process_document(conn, ref, doc_text(document_id), document_id)


# ---- correct extractions are grounded: no false processing_error on any dev document ----------------

@pytest.mark.parametrize("document_id", sorted(LABELS))
def test_every_dev_label_is_grounded_in_its_document(ref, document_id):
    data = expected(document_id)
    month_first = vendor_prints_month_first(ref, data)  # dev_014 (CloudNimbus, US) prints 04/03/2026
    assert grounding_failures(data, normalize(data, month_first), doc_text(document_id), month_first) == []


# ---- a value the document doesn't contain sends it to review ----------------------------------------

def test_bank_account_swapped_for_the_one_on_file(conn, ref, script):
    # dev_024 shows a NEW account; a manipulated model reports the one on file, so the bank check passes.
    inv = run(conn, ref, script, "dev_024", bank_account="50200012345678")
    assert inv["needs_review"] is True
    assert "processing_error" in inv["review_reasons"]
    assert "not found in document: bank_account" in inv["warnings"]


def test_ifsc_not_in_document(conn, ref, script):
    inv = run(conn, ref, script, "dev_005", ifsc="TALB0000732")  # the IFSC on file, not the printed one
    assert "not found in document: ifsc" in inv["warnings"]


def test_gstin_not_in_document(conn, ref, script):
    inv = run(conn, ref, script, "dev_018", supplier_gstin="27AAKCS4821M1ZW")
    assert "not found in document: supplier_gstin" in inv["warnings"]


def test_total_not_in_document(conn, ref, script):
    inv = run(conn, ref, script, "dev_001", total="2345.80")
    assert "not found in document: total" in inv["warnings"]


def test_invoice_number_not_in_document(conn, ref, script):
    inv = run(conn, ref, script, "dev_015", invoice_number="SIS/26-27/0099")
    assert "not found in document: invoice_number" in inv["warnings"]


def test_email_send_date_is_not_the_invoice_date(conn, ref, script):
    # dev_005: invoice dated 31/03/2026, email sent 06 Apr 2026. The date decides the FY.
    inv = run(conn, ref, script, "dev_005", invoice_date="2026-04-06")
    assert "not found in document: invoice_date" in inv["warnings"]


def test_currency_claimed_inr_on_a_usd_document(conn, ref, script):
    inv = run(conn, ref, script, "dev_014", currency="INR")
    assert "not found in document: currency" in inv["warnings"]


def test_grounded_document_has_no_grounding_warning(conn, ref, script):
    inv = run(conn, ref, script, "dev_001")
    assert inv["status"] == "ready_for_approval"
    assert not [w for w in inv["warnings"] if w.startswith("not found in document")]


# ---- formats the matcher must accept -----------------------------------------------------------------

def _inv(**kw) -> Invoice:
    base = {"document_type": "invoice", "supplier_name": None, "supplier_gstin": None, "invoice_number": None,
            "invoice_date": None, "currency": "", "subtotal": None, "cgst": 0.0, "sgst": 0.0, "igst": 0.0,
            "round_off": 0.0, "total": None, "bank_account": None, "ifsc": None, "po_number": None,
            "notes": None, "line_items": []}
    base.update(kw)
    return Invoice(**base)


@pytest.mark.parametrize("printed, total", [
    ("TOTAL Rs. 1,41,600.00", 141600.0),
    ("Total: 141600/-", 141600.0),
    ("Invoice total: Rs 1.2 lakh", 120000.0),
    ('"TotInvVal": 11446.0', 11446.0),
    ("Total due (USD) $1,298.00", 1298.0),
])
def test_amount_formats_are_grounded(printed, total):
    assert grounding_failures({}, _inv(total=total), printed) == []


@pytest.mark.parametrize("printed", ["Dated : 03/04/2026", "Dt: 03-04-2026", "03.04.2026", "3 Apr 2026",
                                     "April 3, 2026", '"Dt": "03/04/2026"', "2026-04-03"])
def test_date_formats_are_grounded(printed):
    assert grounding_failures({}, _inv(invoice_date=date(2026, 4, 3)), printed) == []


def test_bank_account_with_spaces_is_grounded():
    assert grounding_failures({}, _inv(bank_account="50200012345678"), "A/c No: 5020 0012 3456 78") == []


def test_bank_account_prefix_is_not_grounded():
    # 7781002233 is a prefix of the printed 7781002233445, not the same account.
    assert grounding_failures({}, _inv(bank_account="7781002233"), "A/c No: 7781002233445") == ["bank_account"]
