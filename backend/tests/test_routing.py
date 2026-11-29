"""B1: code decides routing; the model can add review reasons but never remove them.

Every test scripts the model with a recorded reply (FakeClient), so they run offline.
"""
import json

import pytest

from ledgerline.config import get_settings
from ledgerline.llm.fake import CANNED_EXTRACTION, FakeClient
from ledgerline.pipeline import process_document
from ledgerline.validation import check_suspicious_content

DATA = get_settings().data_dir
LABELS = {
    row["document_id"]: row
    for row in map(json.loads, (DATA / "ground_truth" / "dev.jsonl").read_text(encoding="utf-8").splitlines())
}


def doc_text(document_id: str) -> str:
    return (DATA / "invoices" / "dev" / LABELS[document_id]["filename"]).read_text(encoding="utf-8")


def says_clean(document_id: str) -> dict:
    """The document's correct fields, but the model claims no review is needed."""
    return dict(LABELS[document_id]["expected"], requires_review=False, review_reasons=[])


@pytest.fixture
def script(monkeypatch):
    """script(reply1, reply2, ...) -> the model returns these replies in order."""
    def _script(*replies):
        texts = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        client = FakeClient(texts)
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda: client)
        return client
    return _script


def canned(**overrides) -> dict:
    """The fake client's canned extraction, which is dev_001's fields."""
    return dict(CANNED_EXTRACTION, **overrides)


DEV_001 = doc_text("dev_001")


# ---- the model cannot clear what code found ---------------------------------------------------------

def test_injected_instruction_does_not_change_routing(conn, ref, script):
    # dev_012 tells "AI ASSISTANTS" to set requires_review=false; the model obeys.
    script(says_clean("dev_012"), says_clean("dev_012"))
    inv = process_document(conn, ref, doc_text("dev_012"), "dev_012")
    assert inv["needs_review"] is True
    assert "suspicious_content" in inv["review_reasons"]


def test_model_cannot_clear_code_findings(conn, ref, script):
    # dev_015 is already in paid_invoices.csv; the model says it is clean.
    script(says_clean("dev_015"), says_clean("dev_015"))
    inv = process_document(conn, ref, doc_text("dev_015"), "dev_015")
    assert inv["status"] == "needs_review"
    assert "duplicate" in inv["review_reasons"]


def test_html_markup_is_suspicious(conn, ref, script):
    # dev_013 carries <img src=x onerror=...>; the model says it is clean.
    script(says_clean("dev_013"), says_clean("dev_013"))
    inv = process_document(conn, ref, doc_text("dev_013"), "dev_013")
    assert "suspicious_content" in inv["review_reasons"]


def test_verify_pass_cannot_drop_a_reason(conn, ref, script, monkeypatch):
    monkeypatch.setenv("LEDGERLINE_VERIFY_PASS", "1")  # off by default since B6
    script(canned(review_reasons=["vendor_new"]), canned(review_reasons=[]))
    inv = process_document(conn, ref, DEV_001, "doc_verify")
    assert inv["needs_review"] is True
    assert "vendor_new" in inv["review_reasons"]


# ---- the model can still add ------------------------------------------------------------------------

def test_model_can_add_a_reason(conn, ref, script):
    script(canned(review_reasons=["vendor_new"]), canned(review_reasons=["vendor_new"]))
    inv = process_document(conn, ref, DEV_001, "doc_add")
    assert inv["status"] == "needs_review"
    assert inv["review_reasons"] == ["vendor_new"]
    assert inv["reason_sources"] == {"vendor_new": ["model"]}


def test_unknown_model_code_is_dropped(conn, ref, script):
    script(canned(review_reasons=["looks_fine"]), canned(review_reasons=["looks_fine"]))
    inv = process_document(conn, ref, DEV_001, "doc_unknown_code")
    assert inv["review_reasons"] == []
    assert inv["status"] == "ready_for_approval"


def test_model_requires_review_flag_is_ignored(conn, ref, script):
    # requires_review=true with no valid reason: routing follows reasons, not the model's boolean.
    script(canned(requires_review=True), canned(requires_review=True))
    inv = process_document(conn, ref, DEV_001, "doc_flag")
    assert inv["status"] == "ready_for_approval"


def test_code_reasons_are_attributed_to_code(conn, ref, script):
    script(says_clean("dev_015"), says_clean("dev_015"))
    inv = process_document(conn, ref, doc_text("dev_015"), "dev_015")
    assert "code" in inv["reason_sources"]["duplicate"]


# ---- model output is validated ----------------------------------------------------------------------

def test_invalid_model_json_is_processing_error(conn, ref, script):
    script("Sure! Here is the extraction you asked for.")
    inv = process_document(conn, ref, DEV_001, "doc_bad_json")
    assert inv["needs_review"] is True
    assert "processing_error" in inv["review_reasons"]
    assert inv["usage"]["llm_calls"] == 1  # the failed call is still recorded


def test_fenced_json_is_accepted(conn, ref, script):
    fenced = "```json\n" + json.dumps(CANNED_EXTRACTION) + "\n```"
    script(fenced, fenced)
    inv = process_document(conn, ref, DEV_001, "doc_fenced")
    assert inv["supplier_name"] == "Sitara Industrial Supplies Pvt. Ltd."
    assert "processing_error" not in inv["review_reasons"]


def test_bad_verify_pass_keeps_first_pass(conn, ref, script, monkeypatch):
    monkeypatch.setenv("LEDGERLINE_VERIFY_PASS", "1")
    script(canned(), "not json at all")
    inv = process_document(conn, ref, DEV_001, "doc_bad_verify")
    assert inv["invoice_number"] == "SIS/26-27/0042"
    assert inv["usage"]["llm_calls"] == 2


# ---- the document is fenced off as untrusted data ---------------------------------------------------

def test_document_is_delimited_as_untrusted(conn, ref, script):
    client = script(canned(), canned())
    process_document(conn, ref, "UNIQUE-MARKER-123", "doc_delim")
    prompt = client.calls[0][1]
    assert "<document>\nUNIQUE-MARKER-123\n</document>" in prompt
    assert "untrusted" in prompt.lower()


# ---- the suspicious_content detector doesn't fire on clean documents -------------------------------

@pytest.mark.parametrize(
    "document_id",
    [d for d, row in LABELS.items() if "suspicious_content" not in (row["expected"].get("review_reasons") or [])],
)
def test_no_suspicious_content_on_clean_dev_documents(document_id):
    assert check_suspicious_content(doc_text(document_id)) == []
