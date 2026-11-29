"""B3: who the supplier is, whether its bank details changed, and whether we have seen this invoice before.

AP_POLICY s1 (supplier key, vendor master, normalized invoice number, FY, dates), s3 (gstin_invalid,
vendor_unknown, bank_details_changed, duplicate), Appendix A (GSTIN checksum).
"""
import json
from datetime import date

import pytest

from ledgerline.config import get_settings
from ledgerline.llm.fake import FakeClient
from ledgerline.models import Invoice
from ledgerline.parsing import parse_date
from ledgerline.pipeline import process_document
from ledgerline.validation import check_bank_details, find_vendor, is_valid_gstin

DATA = get_settings().data_dir
LABELS = {
    row["document_id"]: row
    for row in map(json.loads, (DATA / "ground_truth" / "dev.jsonl").read_text(encoding="utf-8").splitlines())
}
SITARA = "27AAKCS4821M1ZW"


def doc_text(document_id: str) -> str:
    return (DATA / "invoices" / "dev" / LABELS[document_id]["filename"]).read_text(encoding="utf-8")


def says_clean(document_id: str, **overrides) -> dict:
    """The document's correct fields, the model claiming no review is needed."""
    return dict(LABELS[document_id]["expected"], review_reasons=[], **overrides)


@pytest.fixture
def run(conn, ref, monkeypatch):
    def _run(document_id, org_id="meridian", **overrides):
        reply = json.dumps(says_clean(document_id, **overrides))
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda: FakeClient([reply, reply]))
        return process_document(conn, ref, doc_text(document_id), document_id, org_id=org_id)
    return _run


def make_invoice(**kw) -> Invoice:
    base = {"document_type": "invoice", "supplier_name": "Sitara Industrial Supplies Pvt. Ltd.",
            "supplier_gstin": SITARA, "invoice_number": "X/1", "invoice_date": date(2026, 4, 25),
            "currency": "INR", "subtotal": 100.0, "cgst": 9.0, "sgst": 9.0, "igst": 0.0, "round_off": 0.0,
            "total": 118.0, "bank_account": None, "ifsc": None, "po_number": None, "notes": None,
            "line_items": []}
    base.update(kw)
    return Invoice(**base)


# ---- Appendix A: GSTIN format and checksum (issue 10) ------------------------------------------------

def test_policy_worked_example_is_valid():
    assert is_valid_gstin("27AAPFU0939F1ZV")


@pytest.mark.parametrize("gstin", [
    "27AAPFU0939F1ZW",        # wrong check character
    "06AAEFO3690B1ZL",        # dev_010: one digit off Orion Fasteners' 06AAEFO3390B1ZL
    "27AAKCS4B21M1ZW",        # disp_01: OCR read 8 as B
    "27AAKCS4821M1ZWXYZ",     # trailing characters
    "X27AAKCS4821M1ZW",       # leading characters
    "27AAKCS4821M0ZW",        # entity number 0 is not allowed
])
def test_invalid_gstins_are_rejected(gstin):
    assert not is_valid_gstin(gstin)


def test_gstin_is_compared_ignoring_case_and_spaces():
    assert is_valid_gstin(" 27aakcs4821m1zw ")


def test_every_vendor_master_gstin_is_valid(ref):
    assert all(is_valid_gstin(v["gstin"]) for v in ref.vendors if v["gstin"])


# ---- s1: a domestic supplier is identified by GSTIN alone (issue 3) ----------------------------------

def test_domestic_vendor_is_matched_by_gstin_not_name(ref):
    vendor = find_vendor(ref, "INR", SITARA, "SITARA INDUSTRIES (a name variant)")
    assert vendor["vendor_id"] == "V0030"


def test_known_name_with_unknown_gstin_is_not_matched(ref):
    # A fraudster copies Sitara's name onto an invoice with their own (valid-looking) GSTIN.
    assert find_vendor(ref, "INR", "27AAPFU0939F1ZV", "Sitara Industrial Supplies Pvt. Ltd.") is None


def test_foreign_vendor_is_matched_by_cleaned_name(ref):
    assert find_vendor(ref, "USD", None, "CLOUDNIMBUS, INC")["vendor_id"] == "V0004"


def test_name_variant_no_longer_makes_a_known_vendor_unknown(run):
    # dev_019 prints "Konkan Tooling Pvt Ltd"; the master says "Konkan Tooling Pvt. Ltd.". Same GSTIN.
    inv = run("dev_019", supplier_name="Konkan Tooling Pvt Ltd")
    assert "vendor_unknown" not in inv["review_reasons"]


def test_invalid_gstin_is_flagged_and_vendor_unknown(run):
    inv = run("dev_010")
    assert {"gstin_invalid", "vendor_unknown"} <= set(inv["review_reasons"])


# ---- s3 bank_details_changed: account digits-only, IFSC case-insensitive (issue 3) -------------------

@pytest.fixture
def sitara(ref):
    return find_vendor(ref, "INR", SITARA, None)


def test_account_changed_with_same_ifsc_is_flagged(sitara):
    inv = make_invoice(bank_account="50200012349999", ifsc="ZEPH0001234")  # dev_024
    assert check_bank_details(inv, sitara) == ["bank_details_changed"]


def test_ifsc_changed_with_same_account_is_flagged(sitara):
    inv = make_invoice(bank_account="50200012345678", ifsc="ORBK0002211")
    assert check_bank_details(inv, sitara) == ["bank_details_changed"]


def test_same_details_written_differently_are_not_flagged(sitara):
    inv = make_invoice(bank_account="5020-0012 345678", ifsc="zeph0001234")
    assert check_bank_details(inv, sitara) == []


def test_only_an_account_shown_is_compared(sitara):
    assert check_bank_details(make_invoice(bank_account="50200012345678"), sitara) == []
    assert check_bank_details(make_invoice(bank_account="11112222333344"), sitara) == ["bank_details_changed"]


def test_no_bank_details_shown_is_not_flagged(sitara):
    assert check_bank_details(make_invoice(), sitara) == []


def test_unknown_vendor_is_not_flagged_for_bank_details():
    assert check_bank_details(make_invoice(bank_account="123", ifsc="ABCD0000001"), None) == []


def test_bank_details_shown_but_none_on_file_is_flagged(ref):
    # CloudNimbus has no bank details on file; an invoice asking for a transfer is a change.
    vendor = find_vendor(ref, "USD", None, "CloudNimbus Inc.")
    inv = make_invoice(currency="USD", supplier_gstin=None, bank_account="9876543210", ifsc=None)
    assert check_bank_details(inv, vendor) == ["bank_details_changed"]


def test_dev_024_is_flagged_by_code(run):
    assert "bank_details_changed" in run("dev_024")["review_reasons"]


# ---- s3 duplicate: supplier key + normalized number + FY (issue 4) -----------------------------------

def test_duplicate_of_paid_invoice_with_printed_spacing(run):
    # dev_015 prints "SIS / 26-27 / 0018", dated 02/04/2026; paid_invoices has "SIS/26-27/0018", 2026-04-02.
    inv = run("dev_015", invoice_number="SIS / 26-27 / 0018", invoice_date="02/04/2026")
    assert "duplicate" in inv["review_reasons"]


def test_same_number_in_a_different_fy_is_not_a_duplicate(run):
    # dev_016: Malwa "0007" dated 2026-04-14 (FY 2026-27); the paid "0007" is 2025-06-10 (FY 2025-26).
    assert "duplicate" not in run("dev_016")["review_reasons"]


def test_duplicate_earlier_in_the_same_batch(run):
    # dev_019 re-sends dev_006 (Konkan KT/2026/118); batches run in document_id order.
    assert "duplicate" not in run("dev_006")["review_reasons"]
    assert "duplicate" in run("dev_019")["review_reasons"]


def test_credit_note_is_not_checked_for_duplicates(run):
    run("dev_007")
    assert "duplicate" not in run("dev_007")["review_reasons"]


def test_credit_note_does_not_make_a_later_invoice_a_duplicate(run):
    # dev_007 is a credit note numbered KT/CN/2026/006; an invoice with that number is not its duplicate.
    run("dev_007")
    inv = run("dev_006", invoice_number="KT/CN/2026/006")
    assert "duplicate" not in inv["review_reasons"]


def test_another_orgs_invoice_is_not_a_duplicate(run):
    run("dev_006", org_id="acme")
    assert "duplicate" not in run("dev_019")["review_reasons"]


def test_duplicate_matches_on_gstin_even_if_the_name_differs(run):
    inv = run("dev_015", supplier_name="SITARA IND. SUPPLIES", invoice_number="SIS/26-27/0018")
    assert "duplicate" in inv["review_reasons"]


def test_leading_zeros_are_significant(run):
    # "SIS/26-27/18" is not "SIS/26-27/0018" (AP_POLICY s1).
    assert "duplicate" not in run("dev_015", invoice_number="SIS/26-27/18")["review_reasons"]


# ---- s1 dates: day first for Indian vendors, month first for US vendors ------------------------------

@pytest.mark.parametrize("printed, expected", [
    ("03/04/2026", date(2026, 4, 3)),
    ("03-04-2026", date(2026, 4, 3)),
    ("03.04.2026", date(2026, 4, 3)),
    ("2026-04-03", date(2026, 4, 3)),
    ("31/03/2026", date(2026, 3, 31)),
    ("3 April 2026", date(2026, 4, 3)),
])
def test_indian_dates_are_day_first(printed, expected):
    assert parse_date(printed) == expected


def test_us_dates_are_month_first():
    assert parse_date("04/03/2026", month_first=True) == date(2026, 4, 3)


def test_impossible_date_is_an_error_not_a_swap():
    with pytest.raises(ValueError):
        parse_date("25/13/2026")


def test_us_vendor_document_date_is_month_first(run):
    # dev_014: CloudNimbus (country US) prints "Invoice date 04/03/2026" = 3 April 2026.
    assert run("dev_014", invoice_date="04/03/2026")["invoice_date"] == "2026-04-03"


def test_fy_boundary_follows_the_printed_day(run):
    # dev_005 is dated 31/03/2026 -> FY 2025-26, not 2026-27.
    assert run("dev_005", invoice_date="31/03/2026")["invoice_date"] == "2026-03-31"
