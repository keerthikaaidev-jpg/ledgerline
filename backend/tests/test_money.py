"""B5: amounts are exact decimals, parsed from every printed form AP_POLICY s1 lists, and stored as integer
paise. "Amounts are exact decimals with two places. Never store or compare them as binary floating point."
"""
import json
import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from ledgerline import cli
from ledgerline.api import app
from ledgerline.config import REPO_ROOT, get_settings
from ledgerline.llm.fake import CANNED_EXTRACTION, FakeClient
from ledgerline.models import Invoice
from ledgerline.parsing import parse_money
from ledgerline.pipeline import normalize, process_document
from ledgerline.validation import check_totals, grounding_failures

DATA = get_settings().data_dir
LABELS = {
    row["document_id"]: row
    for row in map(json.loads, (DATA / "ground_truth" / "dev.jsonl").read_text(encoding="utf-8").splitlines())
}


def doc_text(document_id: str) -> str:
    return (DATA / "invoices" / "dev" / LABELS[document_id]["filename"]).read_text(encoding="utf-8")


@pytest.fixture
def run(conn, ref, monkeypatch):
    def _run(document_id, reply=None, **overrides):
        reply = reply or dict(LABELS[document_id]["expected"], review_reasons=[], **overrides)
        text = json.dumps(reply)
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda: FakeClient([text, text]))
        return process_document(conn, ref, doc_text(document_id), document_id)
    return _run


# ---- s1: every printed form of an amount -------------------------------------------------------------

@pytest.mark.parametrize("printed, expected", [
    ("1,23,456.00", "123456.00"),          # Indian digit grouping
    ("₹ 2,480.00", "2480.00"),
    ("₹1,41,600.00", "141600.00"),
    ("Rs. 1,200.00", "1200.00"),
    ("Rs 14800.00", "14800.00"),           # dev_018 on the B4 live run crashed on exactly this
    ("RS.250", "250"),
    ("INR 2,480.00", "2480.00"),
    ("34,220/-", "34220"),                 # "/-" suffix
    ("Rs. 34,220/-", "34220"),
    ("₹1.2 lakh", "120000.0"),             # dev_005 prints its subtotal this way
    ("1.5 lakhs", "150000.0"),
    ("2 crore", "20000000"),
    ("1.25 Cr", "12500000.00"),
    ("$1,298.00", "1298.00"),
    ("USD 1,298.00", "1298.00"),
    ("-0.40", "-0.40"),                    # negative round-off
    ("(0.40)", "-0.40"),                   # accounting negative
    ("+0.20", "0.20"),
    (1789.2, "1789.2"),                    # a JSON number: its shortest exact text, not the binary float
    (11446, "11446"),
])
def test_printed_amounts_parse_exactly(printed, expected):
    assert parse_money(printed) == Decimal(expected)
    assert isinstance(parse_money(printed), Decimal)


@pytest.mark.parametrize("printed", ["approx. 23k", "N/A", "12.3.4", "₹", "1,2a3", "lakh", "--5"])
def test_text_that_is_not_an_amount_is_an_error(printed):
    with pytest.raises(ValueError):
        parse_money(printed)


@pytest.mark.parametrize("value", [None, ""])
def test_absent_amount_is_none(value):
    assert parse_money(value) is None


def test_crores_is_not_mistaken_for_rs():
    # "rs" inside "crores" must not be stripped as a currency marker.
    assert parse_money("1 crores") == Decimal(10000000)


# ---- exact arithmetic in the checks ------------------------------------------------------------------

def test_normalized_amounts_are_decimal():
    inv = normalize(dict(CANNED_EXTRACTION))
    assert all(isinstance(v, Decimal) for v in (inv.subtotal, inv.cgst, inv.sgst, inv.igst, inv.round_off, inv.total))
    assert all(isinstance(i.amount, Decimal) for i in inv.line_items)


def _inv(**kw) -> Invoice:
    base = {"document_type": "invoice", "supplier_name": None, "supplier_gstin": None, "invoice_number": "1",
            "invoice_date": date(2026, 4, 25), "currency": "INR", "subtotal": None, "cgst": Decimal(0),
            "sgst": Decimal(0), "igst": Decimal(0), "round_off": Decimal(0), "total": None,
            "bank_account": None, "ifsc": None, "po_number": None, "notes": None, "line_items": []}
    base.update(kw)
    return Invoice(**base)


def test_totals_tolerance_is_exact_at_one_rupee():
    from ledgerline.models import LineItem
    lines = [LineItem("x", None, None, Decimal("0.10")) for _ in range(10)]  # 10 x 0.10 = 1.00 exactly
    assert check_totals(_inv(line_items=lines, total=Decimal("2.00"))) == []             # diff exactly 1.00
    assert check_totals(_inv(line_items=lines, total=Decimal("2.01"))) == ["totals_mismatch"]


def test_parsed_lakh_subtotal_no_longer_breaks_processing(run):
    # dev_005 prints "Taxable value: Rs1.2 lakh"; copied as printed it used to crash parse_amount.
    inv = run("dev_005", subtotal="₹1.2 lakh",
              line_items=[{"description": "Freight", "quantity": "15", "unit_price": "₹8,000.00",
                           "amount": "₹1.2 lakh"}])
    assert "processing_error" not in inv["review_reasons"]
    assert inv["review_reasons"] == ["bank_details_changed"]


def test_live_dev_018_reply_is_processed(run):
    # Replay of the B4 live failure: the model copied a unit price as "Rs 14800.00".
    expected = LABELS["dev_018"]["expected"]
    items = [dict(item, unit_price="Rs " + str(item["unit_price"]).replace(",", "")) for item in expected["line_items"]]
    inv = run("dev_018", line_items=items)
    assert inv["review_reasons"] == ["vendor_unknown"]
    assert inv["required_approvals"] == 1


# ---- stored as integer paise; output as exact two-place strings --------------------------------------

def test_amounts_are_stored_as_integer_paise(run, conn):
    inv = run("dev_001")
    row = conn.execute("SELECT total_paise, cgst_paise, round_off_paise FROM invoices WHERE id = ?",
                       (inv["id"],)).fetchone()
    assert tuple(row) == (2345800, 178920, -40)
    assert all(isinstance(v, int) for v in row)


def test_large_amount_keeps_every_paisa(run, conn):
    # 1,00,00,000.07 has no exact binary-float form at two places once multiplied out.
    inv = run("dev_001", total="1,00,00,000.07")
    row = conn.execute("SELECT total_paise FROM invoices WHERE id = ?", (inv["id"],)).fetchone()
    assert row[0] == 1000000007


def test_contract_output_is_exact_strings(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "dev_001.txt").write_text(doc_text("dev_001"), encoding="utf-8")
    reply = json.dumps(dict(LABELS["dev_001"]["expected"], review_reasons=[]))
    monkeypatch.setattr("ledgerline.extraction.get_client", lambda: FakeClient([reply, reply]))
    out = tmp_path / "pred.jsonl"
    cli.main(["predict", "--input", str(tmp_path / "in"), "--reference", str(DATA / "reference"), "--output",
              str(out)])
    line = json.loads(out.read_text(encoding="utf-8"))
    assert (line["subtotal"], line["cgst"], line["round_off"], line["total"]) == \
        ("19880.00", "1789.20", "-0.40", "23458.00")
    assert line["line_items"][0] == {"description": "SS Hex Bolt M10x40 (Box/100)", "quantity": "12",
                                     "unit_price": "1450.00", "amount": "17400.00"}


def test_payment_instruction_is_exact_paise(tmp_path, monkeypatch, fake_llm):
    monkeypatch.setenv("LEDGERLINE_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("LEDGERLINE_USERS_FILE", str(REPO_ROOT / "backend" / "users.dev.json"))
    client = TestClient(app)
    auth = {"Authorization": "Bearer dev-kavya"}
    invoice_id = client.post("/api/invoices", headers=auth,
                             files={"file": ("dev_001.txt", doc_text("dev_001").encode())}).json()["id"]
    client.post(f"/api/invoices/{invoice_id}/approve", headers=auth, json={"note": "ok"})
    with sqlite3.connect(tmp_path / "api.db") as db:
        assert db.execute("SELECT amount_paise FROM payments WHERE invoice_id = ?", (invoice_id,)).fetchall() \
            == [(2345800,)]


# ---- issue 25: the date must be printed in the vendor's own order ------------------------------------

def test_day_first_vendor_date_must_be_printed_day_first():
    # Printed 03/04/2026 by an Indian vendor is 3 April. A model reading it as 4 March is caught.
    assert grounding_failures({}, _inv(invoice_date=date(2026, 4, 3), currency=""), "Dated : 03/04/2026") == []
    assert grounding_failures({}, _inv(invoice_date=date(2026, 3, 4), currency=""), "Dated : 03/04/2026") \
        == ["invoice_date"]


def test_month_first_vendor_date_must_be_printed_month_first():
    inv = _inv(invoice_date=date(2026, 4, 3), currency="")
    assert grounding_failures({}, inv, "Invoice date 04/03/2026", month_first=True) == []
    assert grounding_failures({}, inv, "Invoice date 03/04/2026", month_first=True) == ["invoice_date"]


def test_model_misreading_the_date_order_goes_to_review(run):
    # dev_015 prints 02/04/2026 (2 April). A model returning ISO 2026-02-04 (4 Feb) would move the FY.
    inv = run("dev_015", invoice_date="2026-02-04")
    assert "not found in document: invoice_date" in inv["warnings"]
