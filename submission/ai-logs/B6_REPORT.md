# B6: Data protection and cost

> **Goal:** answer the DPO's question precisely (no bank account number reaches the provider), make the cost dashboard match the bill, and meet the CTO's targets: ≤ ₹1.50 per document and p95 under 10 s.
> **Status:** ✅ done. Evidence is in [`../evidence/b6/`](../evidence/b6/).

## At a glance

| | Before (B5, `ab87fb9`) | After B6 |
|---|---|---|
| Vendor-master account numbers sent to the provider (30 repository documents) | **1,110**: all 37 accounts in every prompt | **0** ([log](../evidence/b6/prompt_size_and_accounts_before_after.txt)) |
| Account number printed on the document itself | sent in full | masked to the last 4 digits |
| Characters sent per document | 39,202 (2 calls) | **2,872** (1 call), about 14× less |
| Price table | about 1000× too low (Opus 5.5 at $0.004/$0.020 per M) | published prices ($4/$20 per M); unknown model is an error |
| Cost per document, Opus 5.5 | **≈ ₹10.2** (15.6k in / 2.7k out tokens) | **₹1.40** |
| Cost per document, Haiku 5.5 | n/a | **₹0.048** |
| p95 latency | ≈ 30 s | **4.7 s** (Haiku) / 6.5 s (Opus) |
| Full suite | 398 pass | **501 pass** |

## Model comparison: 24 dev documents, live, after B6 ([log](../evidence/b6/run2_comparison.txt))

| Model | Missed reviews | Extra reviews | Exact reasons | Approvals wrong | ₹ / doc | p50 | p95 | Tokens in / out |
|---|---|---|---|---|---|---|---|---|
| **Haiku 5.5** | **0/13** | **0/11** | **24/24** | 0 | **0.048** | 4.0 s | **4.7 s** | 1,270 / 839 |
| Sonnet 5.5 | 0/13 | 1/11 | 21/24 | 0 | 0.54 | 2.8 s | 9.7 s | 1,270 / 361 |
| Opus 5.5 | 0/13 | 0/11 | 24/24 | 0 | 1.40 | 5.2 s | 6.5 s | 1,270 / 541 |

**Recommendation: Haiku 5.5 as the default, with Opus 5.5 as the escalation model** (`LLM_MODEL=claude-haiku-5-5`, `LEDGERLINE_ESCALATION_MODEL=claude-opus-5-5`).
- **Why the cheapest model is enough:** since B1–B5, code decides every routing rule and checks every routing value against the document. The model only has to copy fields off the page, and Haiku does that as well as Opus on this set: 24/24 exact, 0 missed.
- **Cost and speed:** it's about 30× cheaper than Opus per document and has the best p95.
- **Escalation:** a document goes to Opus only when Haiku's output fails validation (unusable, or a value not printed in the document). On this run that was 0 documents, so escalation added nothing.
- **Opus alone also meets the targets** (₹1.40, p95 6.5 s), with no margin on cost.
- **Sonnet is the weakest here.** It added a false `tax_type_mismatch` to dev_009 (Telangana vendor, correctly charging IGST), and its p95 is just under 10 s.

**Caveats:**
- **24 documents is a small sample** (see `EVAL_REPORT.md` for the full evaluation).
- **Each model was run twice**; run 1 exposed the masking bug below.
- **The few-shot examples are gone**, so dev_001–003 are no longer scored on their own labels.

## Issues

### 5 · Bank account numbers sent to the LLM provider (AP_POLICY §5.1, the DPO's question)
- **Problem:** every prompt, twice per document, contained the full vendor master (all 37 vendors' account numbers and IFSCs), the full policy, three complete dev invoices as examples, and the document itself with its account number.
- **Fix:**
  - **What's removed from the prompt:** the vendor master, the policy text and the example invoices. Vendor matching and every rule run in code (B1–B4), so the model doesn't need them (§5.2).
  - **Masking (`privacy.py`):** before sending, every account-like number (9–18 digits, optionally grouped by spaces) is replaced with X's plus its last four digits, which §5.1 allows.
  - **Unmasking:** the model copies the masked form, and code restores the real number locally to compare it with the vendor master. A masked value that can't be matched to the document goes to review.
- **The precise answer for the DPO:** Ledgerline sends the document text with account numbers masked to their last four digits, plus a fixed instruction listing the fields to extract and the review-reason codes. No vendor master, no payment history, no other invoices. GSTINs, names, addresses, amounts and IFSCs on the document itself are still sent, because the task needs them.
- **Proof:** 0 of the vendor accounts or printed accounts appear in the prompt for any of the 30 documents (`test_no_account_number_is_in_any_prompt`). What the provider actually received for dev_005 contains `XXXXXXXXX3445`, not `7781002233445`. dev_024's masked reply was restored to `50200012349999` and flagged `bank_details_changed`, live as well as in `test_masked_account_from_the_model_is_restored_for_the_checks`.
- **Bug found live and fixed:** run 1 masked dev_014's invoice number `CN-2026-04417` as `CN-XXXXX4417`, because hyphen grouping was allowed. All three models returned the masked number, so grounding sent dev_014 to review as `processing_error`. That was safe, but wrong. Now digits may be grouped by spaces only, and never when attached to an identifier by `-` or `/`. `test_masking_never_touches_a_labelled_invoice_number` checks every labelled document ([run 1](../evidence/b6/run1_masking_bug/comparison.txt)).

### 16 · The cost dashboard reported about 1000× too low (the CTO's question)
- **Problem:** `pricing.py` labelled its prices "per million tokens", but every value was the per-million price divided by 1000 (Opus 5.5 at 0.004/0.020 instead of 4/20). Unknown models silently cost $0.
- **Fix:** published per-million prices. An unpriced model is refused when the client is created, before any call, unless `LEDGERLINE_PRICE_PER_MTOK` prices it (for example "0,0" for a local Ollama model).
- **Which number was wrong:** the dashboard. On Opus 5.5 the starter used about 15.6k input and 2.7k output tokens per document, which is about $0.116, or ≈ ₹10.2 per document. 2,400 documents at that size is about $280; the CTO's $165 bill is the same order (October's documents may have been shorter). The dashboard's ₹15 for the month is about 1000× too low. Both numbers can't be right, and the code shows which one isn't.
- **Proof:** see `test_published_prices_per_million_tokens`, `test_cto_bill_reconciles`, `test_unknown_model_price_is_an_error_not_zero` and `test_unknown_model_is_refused_before_any_call`.

### 17 · Over the ₹1.50 / 10 s budget
- **Problem:** Opus, two calls per document, an 18,264-character fixed prompt sent twice, and default effort. That's about ₹10 and about 25 s per document.
- **Fix:**
  - **One call per document.** The verify pass is now off by default (`LEDGERLINE_VERIFY_PASS=1` turns it on); code checks and grounding replace it.
  - **A small prompt.**
  - **Effort `low`** for Anthropic models (`LEDGERLINE_EFFORT`).
  - **Escalation:** one retry on `LEDGERLINE_ESCALATION_MODEL` when validation fails.
  - **A spending cap:** `--max-cost-usd` (or `LEDGERLINE_MAX_COST_USD`). Once a batch reaches it, no more calls are made, and the remaining documents are still written, as `processing_error`, so stopping early never routes anything as ready.
- **Proof:** see the model comparison above, plus `test_one_call_per_document_by_default`, `test_failed_validation_escalates_to_a_stronger_model`, `test_effort_is_sent_to_anthropic` and `test_batch_stops_calling_the_model_at_the_cost_cap`.

### 28 · Hard-coded exchange rate
- **Fix:** `LEDGERLINE_USD_TO_INR` (default 88.0, finance's planning rate), read wherever costs are reported (`test_exchange_rate_is_configurable`).

## Decisions to review
- **The verify pass is off by default.** The handover credited it with +2 points; it now doubles cost and latency for a check that code already does. It's one environment variable to turn back on.
- **Masking is broad.** Any 9–18-digit number not attached to an identifier is masked, phone numbers included. Sending less is the DPO's rule, and a masked phone number costs nothing.
- **The default model is a stakeholder call.** The AP Head asked for "the most accurate model"; the CTO set the budget. On this evidence Haiku is as accurate as Opus for what the model now does, and Opus remains the escalation path. `LLM_MODEL` in `.env` decides; I haven't changed anyone's `.env`.

## Not covered by B6
- **No prompt caching.** The fixed prompt is too short to benefit.
- **No live provider-failover drill.** Escalation is tested offline; a provider outage is still handled by `processing_error` (B1).
