"""Score predictions (OUTPUT_CONTRACT lines) against labelled documents.

What matters to Meridian comes first. "No document that needed review is ever routed as ready" makes the missed-review
count the headline; an unnecessary review costs about Rs 85 of AP time; then cost, latency, and field accuracy.
A labelled document with no prediction line counts as a failure (and as a missed review if it needed review):
the denominator is always every labelled document. The starter's 94% skipped failures and scored only fields.
"""
from __future__ import annotations

import json
from pathlib import Path

# Meridian's production mix (docs/PRODUCT_BRIEF.md and the CFO's email).
MONTHLY_DOCUMENTS = 3000
REVIEW_PREVALENCE = 0.13      # 26 of 200 hand-checked October documents needed review
COST_PER_UNNECESSARY_REVIEW_INR = 85

# The fields the starter's eval/run_eval.py scored, and its normalisation.
STARTER_FIELDS = ("document_type", "supplier_name", "supplier_gstin", "invoice_number", "invoice_date", "currency",
                  "subtotal", "cgst", "sgst", "igst", "total", "po_number")


def load_predictions(path: str | Path) -> dict[str, dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return {row["document_id"]: row for row in map(json.loads, filter(None, lines))}


def load_labels(path: str | Path) -> dict[str, dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return {row["document_id"]: row["expected"] for row in map(json.loads, filter(None, lines))}


def _percentile(values: list[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (numpy's default)."""
    if not values:
        return None
    ordered = sorted(values)
    position = q * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def score(predictions: dict[str, dict], labels: dict[str, dict], exclude: set[str] | None = None) -> dict:
    exclude = exclude or set()
    docs = sorted(d for d in labels if d not in exclude)
    needs = [d for d in docs if labels[d].get("review_reasons")]
    missing = [d for d in docs if d not in predictions]

    def routed_review(d: str) -> bool:
        return d in predictions and bool(predictions[d]["needs_review"])

    missed = [d for d in needs if not routed_review(d)]
    extra = [d for d in docs if d not in needs and routed_review(d)]
    reasons = sorted({r for d in docs for r in labels[d].get("review_reasons") or []}
                     | {r for d in docs if d in predictions for r in predictions[d]["review_reasons"]})
    per_reason = {}
    for reason in reasons:
        tp = sum(reason in (labels[d].get("review_reasons") or []) and d in predictions
                 and reason in predictions[d]["review_reasons"] for d in docs)
        fp = sum(reason not in (labels[d].get("review_reasons") or []) and d in predictions
                 and reason in predictions[d]["review_reasons"] for d in docs)
        fn = sum(reason in (labels[d].get("review_reasons") or []) and not (
            d in predictions and reason in predictions[d]["review_reasons"]) for d in docs)
        per_reason[reason] = {"tp": tp, "fp": fp, "fn": fn,
                              "precision": tp / (tp + fp) if tp + fp else None,
                              "recall": tp / (tp + fn) if tp + fn else None}
    scored = [predictions[d] for d in docs if d in predictions]
    called = [p for p in scored if p["usage"]["llm_calls"]]
    latencies = [p["usage"]["latency_ms"] / 1000 for p in called]
    p50, p95 = _percentile(latencies, 0.5), _percentile(latencies, 0.95)
    return {
        "documents": len(docs),
        "lines_written": len(scored),
        "missing_lines": missing,
        "needs_review_docs": len(needs),
        "missed_reviews": missed,
        "extra_reviews": extra,
        "exact_reasons": sum(set(predictions[d]["review_reasons"]) == set(labels[d].get("review_reasons") or [])
                             for d in docs if d in predictions),
        "approvals_wrong": [d for d in docs if d not in predictions
                            or predictions[d]["required_approvals"] != labels[d]["required_approvals"]],
        "processing_errors": [d for d in docs if d in predictions
                              and "processing_error" in predictions[d]["review_reasons"]],
        "per_reason": per_reason,
        "cost_inr_per_doc": sum(p["usage"]["cost_inr"] for p in scored) / len(scored) if scored else None,
        "latency_p50_s": None if p50 is None else round(p50, 3),
        "latency_p95_s": None if p95 is None else round(p95, 3),
        "llm_calls_per_doc": sum(p["usage"]["llm_calls"] for p in scored) / len(scored) if scored else None,
    }


def _norm(value) -> str:
    """The starter's normalisation, kept exactly: numbers to two places, everything else lower-cased."""
    if value is None:
        return ""
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value).strip().lower()


def starter_field_accuracy(predictions: dict[str, dict], labels: dict[str, dict], fields=STARTER_FIELDS,
                           count_missing: bool = False, exclude: set[str] | None = None) -> dict:
    """The starter's metric: per-field matches. count_missing=False reproduces it (documents that raised were
    skipped, so they left the denominator); count_missing=True counts every field of a failed document as wrong."""
    exclude = exclude or set()
    correct = total = 0
    for d, label in labels.items():
        if d in exclude:
            continue
        if d not in predictions:
            if count_missing:
                total += len(fields)
            continue
        for field in fields:
            total += 1
            correct += _norm(predictions[d].get(field)) == _norm(label.get(field))
    return {"correct": correct, "total": total, "accuracy": correct / total if total else None}


def production_projection(miss_rate: float, extra_rate: float, cost_inr_per_doc: float,
                          monthly: int = MONTHLY_DOCUMENTS, prevalence: float = REVIEW_PREVALENCE) -> dict:
    """What a month at Meridian's volume would look like at these rates (dev-set rates are a rough guide: the dev
    set is deliberately rich in problem cases)."""
    needing = round(monthly * prevalence)
    clean = monthly - needing
    extra = extra_rate * clean
    return {
        "needing_review_per_month": needing,
        "expected_missed_per_month": miss_rate * needing,
        "expected_extra_reviews_per_month": extra,
        "extra_review_cost_inr_per_month": extra * COST_PER_UNNECESSARY_REVIEW_INR,
        "llm_cost_inr_per_month": cost_inr_per_doc * monthly,
    }


def format_report(name: str, m: dict) -> str:
    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    lines = [
        f"## {name}",
        f"documents {m['documents']}, lines written {m['lines_written']} (missing: {m['missing_lines'] or 'none'})",
        (f"MISSED REVIEWS (needed review, routed ready): {len(m['missed_reviews'])}/{m['needs_review_docs']}"
         f" {m['missed_reviews'] or ''}"),
        f"extra reviews: {len(m['extra_reviews'])}/{m['documents'] - m['needs_review_docs']} {m['extra_reviews'] or ''}",
        f"exact reason sets: {m['exact_reasons']}/{m['documents']}",
        f"required_approvals wrong: {len(m['approvals_wrong'])} {m['approvals_wrong'] or ''}",
        f"processing_error: {len(m['processing_errors'])} {m['processing_errors'] or ''}",
        ("cost per document: " + ("n/a" if m["cost_inr_per_doc"] is None else f"Rs {m['cost_inr_per_doc']:.3f}")
         + f" | LLM calls per document: {m['llm_calls_per_doc']}"),
        f"latency p50 {m['latency_p50_s']} s, p95 {m['latency_p95_s']} s",
        "per reason (precision / recall):",
    ]
    lines += [f"  {r:22} tp {v['tp']:2} fp {v['fp']:2} fn {v['fn']:2}  P {pct(v['precision'])}  R {pct(v['recall'])}"
              for r, v in m["per_reason"].items()]
    return "\n".join(lines)
