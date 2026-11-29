"""B7: the evaluation scores what matters to Meridian (routing), counts failures as failures, and can reproduce the
starter's "field accuracy" so its 94% can be explained."""
import json

import pytest

from ledgerline.evaluation import production_projection, score, starter_field_accuracy

LABELS = {
    "d1": {"document_type": "invoice", "invoice_number": "A/1", "total": "100.00", "review_reasons": [],
           "required_approvals": 1},
    "d2": {"document_type": "invoice", "invoice_number": "A/2", "total": "200.00", "review_reasons": ["duplicate"],
           "required_approvals": 1},
    "d3": {"document_type": "invoice", "invoice_number": "A/3", "total": "300.00",
           "review_reasons": ["vendor_new", "suspicious_content"], "required_approvals": 1},
    "d4": {"document_type": "invoice", "invoice_number": "A/4", "total": "400.00", "review_reasons": [],
           "required_approvals": 2},
}


def pred(doc, reasons, approvals=1, total=None, calls=1, cost=0.10, latency=1000):
    label = LABELS[doc]
    return {"document_id": doc, "document_type": "invoice", "invoice_number": label["invoice_number"],
            "total": total or label["total"], "needs_review": bool(reasons), "review_reasons": reasons,
            "required_approvals": approvals,
            "usage": {"llm_calls": calls, "input_tokens": 100, "output_tokens": 50, "cost_inr": cost,
                      "latency_ms": latency}}


def test_missed_review_is_the_headline():
    preds = {"d1": pred("d1", []), "d2": pred("d2", []), "d3": pred("d3", ["suspicious_content"]),
             "d4": pred("d4", [], approvals=2)}
    m = score(preds, LABELS)
    assert m["missed_reviews"] == ["d2"]           # needed review, routed ready
    assert m["extra_reviews"] == []
    assert m["needs_review_docs"] == 2


def test_a_missing_line_counts_as_a_missed_review_and_a_failure():
    m = score({"d1": pred("d1", [])}, LABELS)
    assert set(m["missing_lines"]) == {"d2", "d3", "d4"}
    assert set(m["missed_reviews"]) == {"d2", "d3"}
    assert m["documents"] == 4                     # the denominator is every labelled document


def test_extra_review_is_counted():
    m = score({d: pred(d, ["processing_error"] if d == "d1" else LABELS[d]["review_reasons"],
                       approvals=LABELS[d]["required_approvals"]) for d in LABELS}, LABELS)
    assert m["extra_reviews"] == ["d1"]
    assert m["processing_errors"] == ["d1"]


def test_per_reason_precision_and_recall():
    preds = {"d1": pred("d1", ["duplicate"]), "d2": pred("d2", ["duplicate"]),
             "d3": pred("d3", ["vendor_new"]), "d4": pred("d4", [], approvals=2)}
    r = score(preds, LABELS)["per_reason"]
    assert r["duplicate"] == {"tp": 1, "fp": 1, "fn": 0, "precision": 0.5, "recall": 1.0}
    assert r["suspicious_content"]["recall"] == 0.0
    assert r["vendor_new"]["recall"] == 1.0


def test_approvals_and_exact_reasons():
    preds = {d: pred(d, LABELS[d]["review_reasons"], approvals=1) for d in LABELS}
    m = score(preds, LABELS)
    assert m["approvals_wrong"] == ["d4"]
    assert m["exact_reasons"] == 4


def test_excluded_documents_are_left_out():
    preds = {d: pred(d, LABELS[d]["review_reasons"], approvals=LABELS[d]["required_approvals"]) for d in LABELS}
    assert score(preds, LABELS, exclude={"d1", "d2"})["documents"] == 2


def test_cost_and_latency_are_from_real_usage():
    preds = {d: pred(d, LABELS[d]["review_reasons"], approvals=LABELS[d]["required_approvals"],
                     cost=c, latency=lat) for d, c, lat in zip(LABELS, (0.1, 0.2, 0.3, 0.4), (1000, 2000, 3000, 9000))}
    m = score(preds, LABELS)
    assert m["cost_inr_per_doc"] == pytest.approx(0.25)
    assert m["latency_p50_s"] == 2.5
    assert m["latency_p95_s"] == pytest.approx(8.1)


def test_starter_metric_skips_failures_but_honest_metric_counts_them():
    # The starter's run_eval.py skipped any document that raised, and scored the rest field by field.
    preds = {"d1": pred("d1", []), "d2": pred("d2", [], total="999.00")}
    starter = starter_field_accuracy(preds, LABELS, fields=("invoice_number", "total"), count_missing=False)
    honest = starter_field_accuracy(preds, LABELS, fields=("invoice_number", "total"), count_missing=True)
    assert starter == {"correct": 3, "total": 4, "accuracy": 0.75}
    assert honest == {"correct": 3, "total": 8, "accuracy": 0.375}


def test_starter_metric_with_every_document_failing_has_no_denominator():
    # Every document crashed on the live model: the starter's script divides by zero.
    assert starter_field_accuracy({}, LABELS, count_missing=False)["accuracy"] is None


def test_production_projection_weights_misses_and_extra_reviews():
    # Meridian: ~3,000 documents a month, 13% need review, Rs 85 of AP time per unnecessary review.
    p = production_projection(miss_rate=0.0, extra_rate=0.10, cost_inr_per_doc=0.05)
    assert p["needing_review_per_month"] == 390
    assert p["expected_missed_per_month"] == 0
    assert p["expected_extra_reviews_per_month"] == pytest.approx(261)
    assert p["extra_review_cost_inr_per_month"] == pytest.approx(261 * 85)
    assert p["llm_cost_inr_per_month"] == pytest.approx(150)


def test_scores_a_real_prediction_file(tmp_path):
    path = tmp_path / "p.jsonl"
    path.write_text("\n".join(json.dumps(pred(d, LABELS[d]["review_reasons"])) for d in LABELS), encoding="utf-8")
    from ledgerline.evaluation import load_predictions
    assert set(load_predictions(path)) == set(LABELS)
