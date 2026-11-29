from ledgerline.config import get_settings
from ledgerline.pipeline import process_document

# The fake client's canned extraction is dev_001's fields, so its text grounds them.
DEV_001 = (get_settings().data_dir / "invoices" / "dev" / "dev_001.txt").read_text(encoding="utf-8")


def test_process_document_persists_invoice(conn, ref, fake_llm):
    invoice = process_document(conn, ref, DEV_001, "doc_001", filename="doc_001.txt")
    assert invoice["supplier_name"] == "Sitara Industrial Supplies Pvt. Ltd."
    assert invoice["total"] == 23458.0
    assert invoice["invoice_date"] == "2026-04-25"
    assert invoice["status"] == "ready_for_approval"
    assert invoice["usage"]["llm_calls"] == 1  # one call per document since B6


def test_document_text_reaches_the_model(conn, ref, fake_llm):
    process_document(conn, ref, "UNIQUE-MARKER-123", "doc_002")
    assert "UNIQUE-MARKER-123" in fake_llm.calls[0][1]


def test_line_items_are_stored(conn, ref, fake_llm):
    invoice = process_document(conn, ref, DEV_001, "doc_003")
    assert [item["amount"] for item in invoice["line_items"]] == ["17400.00", "2480.00"]
