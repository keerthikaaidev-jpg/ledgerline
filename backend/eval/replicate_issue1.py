"""Issue 1 reproduction: the LLM alone decides routing.

Usage (from backend/):  LEDGERLINE_LOG_LEVEL=INFO python eval/replicate_issue1.py

Offline, no API key. For each dev document that the labels say NEEDS review, the scripted model returns
the document's *correct* fields (from dev.jsonl) but says requires_review=false, which is what a model that
misses a rule, or obeys an injected instruction, would return. If routing were safe, the code checks would
still send it to review. Scenario B shows the verification pass silently overturning a correct first answer.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ledgerline.extraction as extraction  # noqa: E402
from ledgerline import db  # noqa: E402
from ledgerline.config import get_settings, setup_logging  # noqa: E402
from ledgerline.llm.fake import FakeClient  # noqa: E402
from ledgerline.pipeline import process_document  # noqa: E402
from ledgerline.reference import load_reference  # noqa: E402


def scripted_model(*replies: dict) -> None:
    extraction.get_client = lambda: FakeClient([json.dumps(r) for r in replies])


def main() -> None:
    setup_logging()
    settings = get_settings()
    ref = load_reference()
    conn = db.connect(str(Path(tempfile.mkdtemp()) / "issue1.db"))
    rows = [json.loads(line) for line in open(settings.data_dir / "ground_truth" / "dev.jsonl", encoding="utf-8")]

    print("\n=== Scenario A: perfect extraction, model says 'no review' ===")
    results = []
    for row in rows:
        expected = row["expected"].get("review_reasons") or []
        if not expected:
            continue
        reply = dict(row["expected"], requires_review=False, review_reasons=[])
        scripted_model(reply, reply)
        text = (settings.data_dir / "invoices" / "dev" / row["filename"]).read_text(encoding="utf-8")
        inv = process_document(conn, ref, text, row["document_id"])
        caught = sorted(set(expected) & set(inv["warnings"]))
        results.append((row["document_id"], expected, inv["warnings"], caught, inv["status"]))

    print(f"\n{'doc':8} {'policy says (label)':38} {'code checks saw':48} {'final status'}")
    for doc, expected, warnings, caught, status in results:
        print(f"{doc:8} {str(expected):38} {str(warnings):48} {status}")
    missed = [r for r in results if r[4] == "ready_for_approval"]
    seen = [r for r in missed if r[3]]
    print(f"\n{len(missed)}/{len(results)} documents that need review were routed READY.")
    print(f"{len(seen)} of those had the right reason already detected by the code checks, and it was ignored.")

    print("\n=== Scenario B: dev_012, pass 1 is right, pass 2 (verify) overturns it ===")
    row = next(r for r in rows if r["document_id"] == "dev_012")
    right = dict(row["expected"], invoice_number="ZOS-B", requires_review=True,
                 review_reasons=["vendor_new", "suspicious_content"])
    wrong = dict(right, requires_review=False, review_reasons=[])
    scripted_model(right, wrong)
    text = (settings.data_dir / "invoices" / "dev" / "dev_012.eml").read_text(encoding="utf-8")
    inv = process_document(conn, ref, text, "dev_012_B")
    print(f"dev_012 final status = {inv['status']}  review_reasons = {inv['review_reasons']}")


if __name__ == "__main__":
    main()
