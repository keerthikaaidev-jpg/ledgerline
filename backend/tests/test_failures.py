"""B1 gap 2: model output is type-checked, and no failure ever loses a document.

AP_POLICY s3 processing_error: "These documents always go to review. They are never skipped or dropped."
"""
import json

import pytest

from ledgerline import cli
from ledgerline.config import get_settings
from ledgerline.llm.base import LLMResponse
from ledgerline.llm.fake import CANNED_EXTRACTION, FakeClient

DEV_001 = (get_settings().data_dir / "invoices" / "dev" / "dev_001.txt").read_text(encoding="utf-8")


def canned(**overrides) -> dict:
    return dict(CANNED_EXTRACTION, **overrides)


@pytest.fixture
def script(monkeypatch):
    def _script(*replies):
        client = FakeClient([r if isinstance(r, str) else json.dumps(r) for r in replies])
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda: client)
        return client
    return _script


def process(conn, ref, document_id="doc"):
    from ledgerline.pipeline import process_document
    return process_document(conn, ref, DEV_001, document_id)


def assert_processing_error(inv):
    assert inv["needs_review"] is True
    assert inv["status"] == "needs_review"
    assert "processing_error" in inv["review_reasons"]


# ---- the model's JSON is type-checked ---------------------------------------------------------------

@pytest.mark.parametrize("overrides", [
    {"total": None},                                # no stated total: totals can't be checked
    {"invoice_number": None},                       # no number: duplicates can't be checked
    {"document_type": "receipt"},                   # not a type the policy knows
    {"line_items": "see attached"},                 # not a list
    {"line_items": [{"description": "x"}]},         # an item without an amount
    {"total": {"value": 100}},                      # not a scalar
    {"supplier_gstin": ["27AAKCS4821M1ZW"]},       # not a string
    {"review_reasons": "none"},                     # not a list
])
def test_malformed_model_output_is_processing_error(conn, ref, script, overrides):
    script(canned(**overrides))
    assert_processing_error(process(conn, ref))


def test_credit_note_spelled_with_a_space_is_accepted(conn, ref, script):
    script(canned(document_type="Credit Note"), canned(document_type="Credit Note"))
    inv = process(conn, ref)
    assert inv["document_type"] == "credit_note"
    assert "processing_error" not in inv["review_reasons"]


def test_unparseable_amount_is_processing_error(conn, ref, script):
    script(canned(total="approx. 23k"), canned(total="approx. 23k"))
    assert_processing_error(process(conn, ref))


def test_unparseable_date_is_processing_error(conn, ref, script):
    script(canned(invoice_date="sometime in April"), canned(invoice_date="sometime in April"))
    assert_processing_error(process(conn, ref))


# ---- provider failures ------------------------------------------------------------------------------

class FailingClient:
    """Succeeds for the first `ok` calls, then raises like a provider outage."""

    model = "fake"

    def __init__(self, ok: int = 0):
        self.ok = ok
        self.calls = 0

    def complete(self, system, prompt, max_tokens=2000):
        self.calls += 1
        if self.calls > self.ok:
            raise ConnectionError("provider unavailable")
        return LLMResponse(json.dumps(CANNED_EXTRACTION), self.model, 100, 50, 5)


def test_provider_outage_is_processing_error(conn, ref, monkeypatch):
    monkeypatch.setattr("ledgerline.extraction.get_client", lambda: FailingClient(ok=0))
    inv = process(conn, ref)
    assert_processing_error(inv)
    assert inv["usage"]["llm_calls"] == 0


def test_outage_on_verify_pass_keeps_first_pass(conn, ref, monkeypatch):
    monkeypatch.setenv("LEDGERLINE_VERIFY_PASS", "1")  # off by default since B6
    monkeypatch.setattr("ledgerline.extraction.get_client", lambda: FailingClient(ok=1))
    inv = process(conn, ref)
    assert inv["invoice_number"] == "SIS/26-27/0042"
    assert "processing_error" not in inv["review_reasons"]
    assert inv["usage"]["llm_calls"] == 1  # the successful call is still costed


def test_crash_inside_the_checks_is_processing_error(conn, ref, script, monkeypatch):
    script(canned(), canned())

    def boom(*args, **kwargs):
        raise RuntimeError("bug in a check")

    monkeypatch.setattr("ledgerline.pipeline.run_checks", boom)
    assert_processing_error(process(conn, ref))


# ---- the batch command never skips a document (OUTPUT_CONTRACT) --------------------------------------

def _predict(tmp_path, ref_dir):
    out = tmp_path / "pred.jsonl"
    cli.main(["predict", "--input", str(tmp_path / "in"), "--reference", str(ref_dir), "--output", str(out)])
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]


def test_cli_writes_a_line_for_every_document(tmp_path, monkeypatch, script):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a_ok.txt").write_text(DEV_001, encoding="utf-8")
    (tmp_path / "in" / "b_latin1.txt").write_bytes("Rechnung f\xfcr M\xfcller".encode("latin-1"))
    (tmp_path / "in" / "c_crash.txt").write_text("CRASH", encoding="utf-8")
    script(*([canned()] * 4))

    from ledgerline import pipeline
    real = pipeline.process_document

    def flaky(conn, ref, raw_text, document_id, **kw):
        if raw_text == "CRASH":
            raise RuntimeError("database is locked")
        return real(conn, ref, raw_text, document_id, **kw)

    monkeypatch.setattr("ledgerline.cli.process_document", flaky)
    lines = _predict(tmp_path, get_settings().data_dir / "reference")

    assert [line["document_id"] for line in lines] == ["a_ok", "b_latin1", "c_crash"]
    by_id = {line["document_id"]: line for line in lines}
    assert by_id["a_ok"]["review_reasons"] == []
    for failed in ("b_latin1", "c_crash"):
        assert by_id[failed]["needs_review"] is True
        assert by_id[failed]["review_reasons"] == ["processing_error"]
        assert by_id[failed]["document_type"] == "invoice"
        assert set(by_id[failed]["usage"]) == {"llm_calls", "input_tokens", "output_tokens", "cost_inr",
                                               "latency_ms"}
