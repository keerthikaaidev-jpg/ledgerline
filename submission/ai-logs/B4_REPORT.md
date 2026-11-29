# B4: The remaining policy rules

> **Goal:** every AP_POLICY §3 review code and the §4.1 approval count are decided by code, so no rule depends on the model noticing it.
> **Status:** ✅ done. Evidence is in [`../evidence/b4/`](../evidence/b4/).

## At a glance

| | Before (B3, `c791e49`) | After B4 |
|---|---|---|
| **Code alone**, 24 dev documents in batch order (model says "no review") | 3/13 missed, 20/24 exact ([log](../evidence/b4/offline_batch_code_only_b3.txt)) | **0/13 missed, 0 extra, 24/24 exact** ([log](../evidence/b4/offline_batch_code_only_b4.txt)) |
| `required_approvals` vs labels | 3/24 wrong: dev_007, 014, 017 | **0/24 wrong** ([log](../evidence/b4/required_approvals_vs_labels.txt)) |
| Full suite | 276 pass | **357 pass** ([log](../evidence/b4/tests_after_b4.txt)) |
| Live batch, Opus | 24/24 exact reasons, 3 wrong approvals | **0/13 missed, 0 extra**; 23/24 exact; 1 approval count off (dev_018, an amount-parsing issue, see below) |

**What this means:** routing no longer depends on the model at all for the dev set. A model that extracts correct fields but says "no review" on everything still routes all 24 documents exactly per the labels.

## Issues

### 11 · `credit_note`, `foreign_currency` and `vendor_new` were never checked in code
- **Problem:** these three codes were raised only if the model noticed them. Code alone missed dev_007 (credit note), dev_011 (new vendor) and dev_014 (USD).
- **Fix:**
  - **`credit_note`:** read from the **document itself**: an e-invoice with `DocDtls.Typ = CRN`, or a title line ("CREDIT NOTE", "Tax Credit Note", an email subject "Credit Note …"). A remark that merely mentions a credit note doesn't count. The document overrides the model's label.
  - **`foreign_currency`:** any non-INR currency. B1's grounding stops the model claiming INR on a document that shows a foreign currency.
  - **`vendor_new`:** the matched vendor's `onboarded_on` is fewer than 90 days before the document date, or after it.
  - **A document date is now required.** Without one, neither the FY nor `vendor_new` can be checked, so it's a `processing_error`.
- **Proof:**
  - **Credit notes:** dev_007 is a credit note even when the model labels it "invoice", and only dev_007 in the dev set is detected as one. See `test_e_invoice_crn_is_a_credit_note_even_if_the_model_says_invoice` and `test_only_dev_007_is_a_credit_note_in_the_dev_set`.
  - **Foreign currency:** dev_014 gets `foreign_currency` raised by code.
  - **New vendors:** dev_011 (Shakti, 23 days) and dev_012 (Zenith, 19 days) are raised by code. The boundary is 89 days → new, 90 → not new. See `test_vendor_new_boundary`.

### 12 · Required approvals wrong
- **Problem:** the rule was `2 if total > 500000 else 1`, so:
  - **dev_017**, exactly ₹5,00,000, got 1 (the policy says "or more").
  - **dev_014**, foreign currency, got 1 (the policy says 2).
  - **dev_007**, a credit note, got 1 (the policy says 0).
- **Fix:** `required_approvals()` gives credit note → 0, foreign → 2, `Decimal(total) ≥ 5,00,000.00` → 2, otherwise 1. An unknown total gets the stricter 2. B2 already refuses to approve credit notes and never allows fewer than one human approval.
- **Proof:** 0/24 wrong against the labels. See `test_required_approvals` (6 cases, including 4,99,999.99 → 1 and exactly 5,00,000.00 → 2) and `test_required_approvals_match_every_dev_label`.

## Live batch: 24 dev documents, `claude-opus-5-5`

[Predictions](../evidence/b4/live_dev_batch_b4.jsonl) · [score](../evidence/b4/live_dev_batch_b4_score.txt)

| | B3 live run | B4 live run |
|---|---|---|
| Missed reviews | 0/13 | **0/13** |
| Extra reviews | 0/11 | **0/11** |
| Exact reason sets | 24/24 | 23/24 |
| Wrong `required_approvals` | 3 (dev_007, 014, 017) | 1 (dev_018) |
| p50 / p95 latency | 24.4 s / 30.5 s | 23.4 s / 28.9 s |

**dev_018 is a real live failure, and the safety net caught it.**
- **What happened:** on this run the model copied one line item's unit price as `"Rs 14800.00"`. The starter's `parse_amount` strips `₹` and `INR` but not `Rs`, so it raised `ValueError: could not convert string to float: 'Rs 14800.00'`.
- **How it was handled:** B1's handling turned that into `processing_error`. The document was written, routed to review (its label needs review anyway, as `vendor_unknown`), and given the stricter 2 approvals because its total couldn't be trusted. Nothing was dropped or routed as ready.
- **What it shows:** this is issue 7 (amount formats), scheduled for **B5**. The same document parsed fine on the B1 and B3 runs, where the model happened to leave the prefix off. Model output varies between runs, which is exactly why parsing must accept every printed form the policy lists.

**Caveats:** dev_001–003 are leaked few-shot examples (B7), and this is one run.

## Decisions to review
- **The document decides whether it's a credit note, not the model.** A model calling an invoice a "credit note" (to dodge the duplicate check, for example) gains nothing: credit notes always go to review and can't be approved for payment.
- **A document dated before the vendor's onboarding counts as `vendor_new`.** That's the stricter reading of "fewer than 90 days before".
- **A missing or unreadable `onboarded_on` counts as new.** We can't show the vendor is established.
- **An unknown total needs 2 approvals.** The policy doesn't say; this errs toward more checking.
- **`disp_06` (Shakti)** is dated 25/06/2026, 97 days after onboarding, so it's *not* `vendor_new` by date. The email was sent on 28/04/2026, though, only 39 days after onboarding. That future-dated invoice is a ruling for `RULINGS.md`.

## Not covered by B4
- **Amount parsing and `Decimal` money** are B5. The ₹5 lakh comparison already uses `Decimal`. The live run hit this on dev_018 (`"Rs 14800.00"`).
- **The title rule is only tested on synthetic text.** No text-format credit note exists in the repository.
