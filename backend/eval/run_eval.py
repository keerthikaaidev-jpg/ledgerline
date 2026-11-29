"""Evaluate Ledgerline on the labelled dev set.  Usage (from backend/):

    python eval/run_eval.py                                  # run the batch command on the dev set, then score it
    python eval/run_eval.py --predictions ../submission/predictions_dev.jsonl   # score a file; no model calls

Headline: missed reviews (a document that needed review routed as ready). Then extra reviews, per-reason precision and
recall, required approvals, cost per document and latency, all from real usage. Failed documents count as failures.
It also reproduces the starter's "field accuracy" (the handover's 94%) two ways, so the two can be compared.
See ledgerline/evaluation.py.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ledgerline import cli
from ledgerline.config import get_settings
from ledgerline.evaluation import (
    format_report,
    load_labels,
    load_predictions,
    production_projection,
    score,
    starter_field_accuracy,
)

FEW_SHOT_LEAKED = {"dev_001", "dev_002", "dev_003"}  # the starter's prompt contained these documents and their labels


def main(argv: list[str] | None = None) -> None:
    data = get_settings().data_dir
    parser = argparse.ArgumentParser(prog="run_eval")
    parser.add_argument("--predictions", help="score this predictions.jsonl instead of running the pipeline")
    parser.add_argument("--labels", default=str(data / "ground_truth" / "dev.jsonl"))
    parser.add_argument("--exclude", default="", help="comma-separated document_ids to leave out")
    parser.add_argument("--name", default="Ledgerline")
    parser.add_argument("--max-cost-usd", type=float, default=None, help="cap for the pipeline run")
    parser.add_argument("--json", help="also write the metrics here")
    args = parser.parse_args(argv)

    if args.predictions:
        predictions_path = Path(args.predictions)
    else:
        predictions_path = Path(tempfile.mkdtemp(prefix="ledgerline-eval-")) / "predictions_dev.jsonl"
        cli_args = ["predict", "--input", str(data / "invoices" / "dev"), "--reference", str(data / "reference"),
                    "--output", str(predictions_path)]
        if args.max_cost_usd is not None:
            cli_args += ["--max-cost-usd", str(args.max_cost_usd)]
        cli.main(cli_args)

    labels = load_labels(args.labels)
    predictions = load_predictions(predictions_path)
    exclude = {d.strip() for d in args.exclude.split(",") if d.strip()}
    metrics = score(predictions, labels, exclude=exclude)
    print(format_report(args.name, metrics))

    starter = starter_field_accuracy(predictions, labels)
    honest = starter_field_accuracy(predictions, labels, count_missing=True, exclude=FEW_SHOT_LEAKED)
    print("\nfield accuracy, the starter's way (failures skipped, leaked examples included): "
          + ("no documents scored" if starter["accuracy"] is None
             else f"{starter['correct']}/{starter['total']} = {starter['accuracy']:.1%}"))
    print("field accuracy, failures counted and leaked dev_001-003 removed: "
          + ("n/a" if honest["accuracy"] is None else f"{honest['correct']}/{honest['total']} = {honest['accuracy']:.1%}"))

    n = metrics["documents"]
    projection = production_projection(
        miss_rate=len(metrics["missed_reviews"]) / max(metrics["needs_review_docs"], 1),
        extra_rate=len(metrics["extra_reviews"]) / max(n - metrics["needs_review_docs"], 1),
        cost_inr_per_doc=metrics["cost_inr_per_doc"] or 0.0,
    )
    print("\nat Meridian's volume (3,000/month, 13% need review), at these dev-set rates:")
    print(f"  missed reviews {projection['expected_missed_per_month']:.1f}/month of "
          f"{projection['needing_review_per_month']} | extra reviews {projection['expected_extra_reviews_per_month']:.0f}"
          f"/month = Rs {projection['extra_review_cost_inr_per_month']:,.0f} of AP time | "
          f"LLM Rs {projection['llm_cost_inr_per_month']:,.0f}/month")
    if args.json:
        Path(args.json).write_text(json.dumps({"metrics": metrics, "starter_metric": starter,
                                               "honest_field_accuracy": honest, "projection": projection}, indent=2),
                                   encoding="utf-8")


if __name__ == "__main__":
    main()
