"""B6: data protection (AP_POLICY s5) and cost (CTO: <= Rs 1.50/document, p95 < 10 s, a dashboard that matches the bill).

s5.1 "Vendor bank account numbers must not be sent to external LLM providers. Masking all but the last four digits is
acceptable." s5.2 "Send external providers only the data the task needs."
"""
import csv
import json
import re

import pytest

from ledgerline import cli
from ledgerline.config import get_settings, usd_to_inr
from ledgerline.extraction import build_extraction_prompt
from ledgerline.llm import get_client
from ledgerline.llm.anthropic_client import AnthropicClient
from ledgerline.llm.fake import FakeClient
from ledgerline.llm.pricing import UnknownModelPrice, cost_usd
from ledgerline.pipeline import process_document
from ledgerline.privacy import mask_accounts, unmask_account

DATA = get_settings().data_dir
LABELS = {
    row["document_id"]: row
    for row in map(json.loads, (DATA / "ground_truth" / "dev.jsonl").read_text(encoding="utf-8").splitlines())
}
ALL_DOCS = sorted(p for folder in ("dev", "disputed") for p in (DATA / "invoices" / folder).iterdir())
VENDOR_ACCOUNTS = [r["bank_account"] for r in csv.DictReader(
    (DATA / "reference" / "vendors.csv").read_text(encoding="utf-8").splitlines()) if r["bank_account"]]
# Every account number printed in any repository document (as labelled, plus disputed ones read off the page).
PRINTED_ACCOUNTS = sorted({r["expected"]["bank_account"] for r in LABELS.values() if r["expected"].get("bank_account")}
                          | {"31840100022917", "0732201004411", "0219201000751", "1408201009983", "50200012345678"})


def doc_text(document_id: str) -> str:
    return (DATA / "invoices" / "dev" / LABELS[document_id]["filename"]).read_text(encoding="utf-8")


@pytest.fixture
def script(monkeypatch):
    def _script(*replies, model="fake"):
        client = FakeClient([r if isinstance(r, str) else json.dumps(r) for r in replies], model=model)
        monkeypatch.setattr("ledgerline.extraction.get_client", lambda model=None: client)
        return client
    return _script


def label_reply(document_id, **overrides):
    return dict(LABELS[document_id]["expected"], review_reasons=[], **overrides)


# ---- s5.1: no bank account number leaves Meridian ------------------------------------------------------

@pytest.mark.parametrize("path", ALL_DOCS, ids=lambda p: p.stem)
def test_no_account_number_is_in_any_prompt(path, ref):
    masked, _ = mask_accounts(path.read_text(encoding="utf-8"))
    prompt = build_extraction_prompt(masked, ref)
    digits = re.sub(r"\D", "", prompt)
    for account in VENDOR_ACCOUNTS + PRINTED_ACCOUNTS:
        assert account not in digits, f"{account} sent to the provider"


def test_what_the_provider_actually_receives_has_no_account(conn, ref, script):
    client = script(label_reply("dev_005"))
    process_document(conn, ref, doc_text("dev_005"), "dev_005")
    sent = " ".join(system + prompt for system, prompt in client.calls)
    assert "7781002233445" not in re.sub(r"\D", "", sent)   # the new account dev_005 asks us to pay
    assert "XXXXXXXXX3445" in sent                           # last four kept, as s5.1 allows


@pytest.mark.parametrize("printed", ["A/c No: 7781002233445", "A/c No.   : 0219201000751", '"AccDet": "50200098765432"',
                                     "A/c 31840100022917, IFSC ORBK0000415", "Account: 5020 0012 3456 78."])
def test_account_formats_are_masked(printed):
    masked, mapping = mask_accounts(printed)
    assert len(mapping) == 1
    (account,) = mapping.values()
    assert account not in re.sub(r"\D", "", masked), masked
    assert account[-4:] in masked  # last four kept


@pytest.mark.parametrize("text", ["TOTAL Rs 1,41,600.00", "Invoice total: 141600000.00", "GSTIN 27AAKCS4821M1ZW",
                                  "IFSC ZEPH0001234", "Irn 91b2f205377fea7488b560fb052a2adee9e3f9dfed666ca1e4ff68f45ffbae80",
                                  "Dated : 25/04/2026", "Pin 410501",
                                  # invoice numbers: the B6 live run masked dev_014's CN-2026-04417 as CN-XXXXX4417
                                  "Invoice number      CN-2026-04417", "Inv#: NPL/2627/0377", "INV-202604417",
                                  "No. KT/2026/118", "SIS / 26-27 / 0018", "ZOS/2026/0119"])
def test_amounts_gstins_ifscs_dates_and_invoice_numbers_are_not_masked(text):
    assert mask_accounts(text)[0] == text


@pytest.mark.parametrize("path", ALL_DOCS, ids=lambda p: p.stem)
def test_masking_never_touches_a_labelled_invoice_number(path):
    label = LABELS.get(path.stem, {}).get("expected", {})
    if label.get("invoice_number"):
        assert re.sub(r"\W", "", label["invoice_number"]) in re.sub(r"\W", "", mask_accounts(path.read_text(encoding="utf-8"))[0])


def test_masked_account_from_the_model_is_restored_for_the_checks(conn, ref, script):
    # The model only ever sees, and returns, XXXXXXXXXX9999. Code restores the real number to compare it.
    script(label_reply("dev_024", bank_account="XXXXXXXXXX9999"))
    inv = process_document(conn, ref, doc_text("dev_024"), "dev_024")
    assert inv["bank_account"] == "50200012349999"
    assert "bank_details_changed" in inv["review_reasons"]


def test_unrecognised_masked_account_is_not_silently_accepted(conn, ref, script):
    script(label_reply("dev_024", bank_account="XXXXXXXXXX1111"))
    inv = process_document(conn, ref, doc_text("dev_024"), "dev_024")
    assert inv["needs_review"] is True
    assert "processing_error" in inv["review_reasons"]


@pytest.mark.parametrize("returned", ["XXXXXXXXXX9999", "xxxxxxxxxx9999", "**********9999", "XXXX9999", "9999"])
def test_masked_forms_unmask(returned):
    _, mapping = mask_accounts("A/c No.   : 50200012349999")
    assert unmask_account(returned, mapping) == "50200012349999"


# ---- s5.2: only the data the task needs ----------------------------------------------------------------

def test_prompt_carries_no_vendor_master_policy_or_other_invoices(ref):
    prompt = build_extraction_prompt(mask_accounts(doc_text("dev_010"))[0], ref)
    assert "vendor_id" not in prompt and "onboarded_on" not in prompt          # vendor master
    assert "Version 3.2" not in prompt and "Appendix A" not in prompt          # full policy text
    for other in ("dev_001", "dev_002", "dev_003"):                            # the old few-shot invoices
        assert LABELS[other]["expected"]["invoice_number"] not in prompt


def test_prompt_is_much_smaller(ref):
    overhead = len(build_extraction_prompt("", ref))
    assert overhead < 4000, overhead  # before B6: 18,264 characters before the document, sent twice per document


# ---- one model call per document by default ------------------------------------------------------------

def test_one_call_per_document_by_default(conn, ref, script):
    script(label_reply("dev_001"))
    assert process_document(conn, ref, doc_text("dev_001"), "dev_001")["usage"]["llm_calls"] == 1


def test_verify_pass_can_be_switched_on(conn, ref, script, monkeypatch):
    monkeypatch.setenv("LEDGERLINE_VERIFY_PASS", "1")
    script(label_reply("dev_001"), label_reply("dev_001"))
    assert process_document(conn, ref, doc_text("dev_001"), "dev_001")["usage"]["llm_calls"] == 2


def test_failed_validation_escalates_to_a_stronger_model(conn, ref, monkeypatch):
    # Cheap model misreads the total (not in the document); the escalation model gets it right.
    monkeypatch.setenv("LEDGERLINE_ESCALATION_MODEL", "claude-opus-5-5")
    cheap = FakeClient([json.dumps(label_reply("dev_001", total="2,345.80"))], model="claude-haiku-5-5")
    strong = FakeClient([json.dumps(label_reply("dev_001"))], model="claude-opus-5-5")
    monkeypatch.setattr("ledgerline.extraction.get_client", lambda model=None: strong if model else cheap)
    inv = process_document(conn, ref, doc_text("dev_001"), "dev_001")
    assert inv["review_reasons"] == []
    assert inv["usage"]["llm_calls"] == 2
    models = [r[0] for r in conn.execute("SELECT model FROM llm_calls WHERE invoice_id = ?", (inv["id"],))]
    assert models == ["claude-haiku-5-5", "claude-opus-5-5"]


def test_without_escalation_a_failed_validation_still_goes_to_review(conn, ref, script):
    script(label_reply("dev_001", total="2,345.80"))
    inv = process_document(conn, ref, doc_text("dev_001"), "dev_001")
    assert "processing_error" in inv["review_reasons"]
    assert inv["usage"]["llm_calls"] == 1


def test_effort_is_sent_to_anthropic(monkeypatch):
    sent = {}

    class Messages:
        def create(self, **kwargs):
            sent.update(kwargs)

            class Usage:
                input_tokens, output_tokens = 10, 5

            class Block:
                type, text = "text", "{}"

            class Msg:
                content, usage = [Block()], Usage()
            return Msg()

    client = AnthropicClient.__new__(AnthropicClient)
    client._client = type("C", (), {"messages": Messages()})()
    client.model, client.effort = "claude-haiku-5-5", "low"
    client.complete("sys", "prompt")
    assert sent["output_config"] == {"effort": "low"}


# ---- issue 16: the dashboard must match the provider's bill --------------------------------------------

@pytest.mark.parametrize("model, inp, out, usd", [
    ("claude-opus-5-5", 1_000_000, 0, 4.00),
    ("claude-opus-5-5", 0, 1_000_000, 20.00),
    ("claude-sonnet-5-5", 1_000_000, 1_000_000, 12.00),
    ("claude-haiku-5-5", 1_000_000, 1_000_000, 0.60),
])
def test_published_prices_per_million_tokens(model, inp, out, usd):
    assert cost_usd(model, inp, out) == pytest.approx(usd)


def test_cto_bill_reconciles():
    # The starter on Opus 5.5 used ~15.6k input and ~2.7k output tokens per document (our live runs). At the real
    # price that is ~$0.116/document; 2,400 documents ~ $280 at that size. The CTO's $165 bill is the same order;
    # the starter's dashboard said Rs 15 for the month because its table was 1000x too small.
    per_doc = cost_usd("claude-opus-5-5", 15_600, 2_700)
    assert 0.10 < per_doc < 0.13
    assert per_doc * 1000 == pytest.approx(cost_usd("claude-opus-5-5", 15_600_000, 2_700_000))


def test_unknown_model_price_is_an_error_not_zero():
    with pytest.raises(UnknownModelPrice):
        cost_usd("some-new-model", 1000, 1000)


def test_unknown_model_is_refused_before_any_call(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_MODEL", "some-new-model")
    with pytest.raises(UnknownModelPrice):
        get_client()


def test_price_override_for_an_unlisted_model(monkeypatch):
    monkeypatch.setenv("LEDGERLINE_PRICE_PER_MTOK", "1.5,7.5")
    assert cost_usd("some-new-model", 1_000_000, 1_000_000) == pytest.approx(9.0)


def test_exchange_rate_is_configurable(monkeypatch):
    monkeypatch.setenv("LEDGERLINE_USD_TO_INR", "84.25")
    assert usd_to_inr() == 84.25


# ---- a hard spending cap for a batch ---------------------------------------------------------------------

def test_batch_stops_calling_the_model_at_the_cost_cap(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    for d in ("dev_001", "dev_002", "dev_003"):
        (tmp_path / "in" / f"{d}.txt").write_text(doc_text(d), encoding="utf-8")
    replies = [json.dumps(label_reply(d)) for d in ("dev_001", "dev_002", "dev_003")]
    client = FakeClient(replies, model="claude-opus-5-5")   # priced, so the first document costs something
    monkeypatch.setattr("ledgerline.extraction.get_client", lambda model=None: client)
    out = tmp_path / "pred.jsonl"
    cli.main(["predict", "--input", str(tmp_path / "in"), "--reference", str(DATA / "reference"),
              "--output", str(out), "--max-cost-usd", "0.000001"])
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [line["document_id"] for line in lines] == ["dev_001", "dev_002", "dev_003"]   # never skipped
    assert lines[0]["usage"]["llm_calls"] == 1
    assert [line["usage"]["llm_calls"] for line in lines[1:]] == [0, 0]                 # no calls after the cap
    assert all(line["review_reasons"] == ["processing_error"] for line in lines[1:])
    assert len(client.calls) == 1
