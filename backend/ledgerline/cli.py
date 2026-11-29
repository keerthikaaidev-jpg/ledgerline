"""Batch processing.  This is the interface Meridian's nightly batch job uses:

    python -m ledgerline.cli predict --input ../data/invoices/dev --reference ../data/reference \
        --output ../submission/predictions_dev.jsonl

See docs/OUTPUT_CONTRACT.md for the output format.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from . import db
from .config import setup_logging
from .parsing import from_paise, money_str
from .pipeline import process_document
from .reference import load_reference

SUPPORTED_SUFFIXES = {".txt", ".eml", ".json"}
MONEY_FIELDS = ["subtotal", "cgst", "sgst", "igst", "round_off", "total"]
TEXT_FIELDS = ["document_type", "supplier_name", "supplier_gstin", "invoice_number", "invoice_date", "currency",
               "bank_account", "ifsc", "po_number"]


def _money(invoice: dict, field: str) -> str | None:
    """Two-place string from the exact paise column; the REAL copy only for rows stored before B5."""
    paise = invoice.get(f"{field}_paise")
    if paise is not None:
        return money_str(from_paise(paise))
    return None if invoice[field] is None else money_str(Decimal(str(invoice[field])))


def to_contract(invoice: dict) -> dict:
    out = {"document_id": invoice["document_id"]}
    out.update({f: invoice[f] for f in TEXT_FIELDS})
    out.update({f: _money(invoice, f) for f in MONEY_FIELDS})
    out["line_items"] = invoice["line_items"]
    out["needs_review"] = invoice["needs_review"]
    out["review_reasons"] = invoice["review_reasons"]
    out["required_approvals"] = invoice["required_approvals"]
    out["usage"] = invoice["usage"]
    return out


def processing_error_line(document_id: str) -> dict:
    """OUTPUT_CONTRACT: "Never skip a document." Used when a document can't be read or stored at all."""
    out = {"document_id": document_id, "document_type": "invoice"}
    out.update({f: None for f in TEXT_FIELDS if f != "document_type"})
    out.update({f: None for f in MONEY_FIELDS})
    out.update({
        "line_items": [],
        "needs_review": True,
        "review_reasons": ["processing_error"],
        "required_approvals": 1,
        "usage": {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_inr": 0.0, "latency_ms": 0},
    })
    return out


def predict(args: argparse.Namespace) -> None:
    ref = load_reference(args.reference)
    db_path = args.db or str(Path(tempfile.mkdtemp(prefix="ledgerline-")) / "predict.db")
    conn = db.connect(db_path)
    documents = sorted((p for p in Path(args.input).iterdir() if p.suffix.lower() in SUPPORTED_SUFFIXES),
                       key=lambda p: (p.stem, p.name))  # document_id order
    cap = args.max_cost_usd if args.max_cost_usd is not None else _env_float("LEDGERLINE_MAX_COST_USD")
    failed = 0
    with open(args.output, "w", encoding="utf-8") as out:
        for path in documents:
            spent = _spent_usd(conn)
            if cap is not None and spent >= cap:
                # Spending cap reached: no more model calls. The document is still written (never skipped) and goes
                # to review, so stopping early can never route anything as ready.
                print(f"[processing_error] {path.name}: cost cap ${cap:.4f} reached (spent ${spent:.4f})",
                      file=sys.stderr)
                line = processing_error_line(path.stem)
            else:
                try:
                    text = path.read_bytes().decode("utf-8")
                    line = to_contract(process_document(conn, ref, text, path.stem, filename=path.name))
                except Exception as exc:  # noqa: BLE001  unreadable file or storage failure: still write its line
                    conn.rollback()
                    print(f"[processing_error] {path.name}: {type(exc).__name__}: {exc}", file=sys.stderr)
                    line = processing_error_line(path.stem)
            if "processing_error" in line["review_reasons"]:
                failed += 1
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(f"wrote {len(documents)}/{len(documents)} predictions to {args.output} "
          f"({failed} with processing_error); LLM spend ${_spent_usd(conn):.4f}")


def _spent_usd(conn) -> float:
    return float(conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls").fetchone()[0])


def _env_float(name: str) -> float | None:
    value = os.getenv(name, "").strip()
    return float(value) if value else None


def main(argv: list[str] | None = None) -> None:
    setup_logging()
    parser = argparse.ArgumentParser(prog="ledgerline")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("predict", help="process a folder of documents and write predictions.jsonl")
    p.add_argument("--input", required=True, help="folder containing .txt / .eml / .json documents")
    p.add_argument("--reference", default=None, help="folder with vendors.csv, paid_invoices.csv, buyer.json")
    p.add_argument("--output", required=True, help="where to write predictions (JSON Lines)")
    p.add_argument("--max-cost-usd", type=float, default=None,
                   help="stop calling the model once this batch's LLM spend reaches this many USD; remaining "
                        "documents are written as processing_error (default: LEDGERLINE_MAX_COST_USD, or no cap)")
    p.add_argument("--db", default=None, help="SQLite file to use (default: a fresh temporary database)")
    args = parser.parse_args(argv)
    if args.command == "predict":
        predict(args)


if __name__ == "__main__":
    main()
