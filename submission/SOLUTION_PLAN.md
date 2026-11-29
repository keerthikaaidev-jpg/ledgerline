# Ledgerline: Solution plan

The 29 issues in `ISSUES.md` are grouped into 7 batches by shared code and root cause, and ordered by risk and dependency.
Each batch is one commit with its tests. Every test fails before the fix and passes after, and `FINDINGS.md` is updated as each batch lands.

**Before B1:** run the starter's baseline (`make eval`, `make predict`) with a real key and save the output. It's needed for "the starter's numbers next to yours" in the eval report.

| Batch | Theme | Issues |
|---|---|---|
| B1 ✅ | Code decides routing, and documents are treated as hostile | 1, 23, 26, 9, 14 |
| B2 ✅ | Approvals and payments | 2, 21, 22, 19, 20, 24 |
| B3 ✅ | Identity and duplicates | 3, 4, 10, 6 |
| B4 ✅ | Remaining policy rules | 11, 12 |
| B5 ✅ | Parsing, money, never losing a document | 7, 15, 25 |
| B6 ✅ | Data protection and cost | 5, 16, 17, 28 |
| B7 ✅ | Hardening, eval and tests | 13, 27, 18, 29 |

---

## B1: Code decides routing, and documents are treated as hostile ✅ done

**Issues:** 1 (the LLM decides routing) · 23 (the verify pass can overturn a decision) · 26 (no schema check on model output) · 9 (tax-type `'27' == 27`) · 14 (round-off and ₹1 tolerance, moved from B4)

**Root cause:** `pipeline.py` copies `requires_review` and `review_reasons` from the model. The code checks are only warnings, and the document text is mixed into the instructions.

**Fix:**
- **Routing:** final reasons are the code's findings plus any valid policy codes from the model. The model can add reasons, never remove them.
- **`suspicious_content` in code:** detect text addressed to AI or automated systems, and HTML or script markup, on the raw text.
- **Prompt:** the model only extracts fields. The document is wrapped in delimiters and marked as untrusted data.
- **Verify pass:** it may correct fields but can't remove reasons. Either pass's flags are kept.
- **Model output:** strip code fences and validate against a schema. Invalid output becomes `processing_error`.
- **Issue 9:** compare state codes as strings. This ships here because routing on code would otherwise send every Maharashtra invoice to review.
- **Issue 14:** totals include round-off and allow a ₹1.00 tolerance. Without this, routing on code sends every invoice with a round-off to review.
- **Audit:** store where each reason came from (code or model).

**Tests:** in `tests/test_routing.py`, `test_injected_instruction_does_not_change_routing` (dev_012), `test_model_cannot_clear_code_findings` (dev_015), `test_html_markup_is_suspicious` (dev_013), `test_verify_pass_cannot_drop_a_reason`, `test_model_can_add_a_reason`, `test_unknown_model_code_is_dropped`, `test_model_requires_review_flag_is_ignored`, `test_invalid_model_json_is_processing_error`, `test_fenced_json_is_accepted`, `test_bad_verify_pass_keeps_first_pass`, `test_document_is_delimited_as_untrusted`, and `test_no_suspicious_content_on_clean_dev_documents` (all 22 clean dev documents). In `tests/test_validation.py`, `test_intra_state_igst_is_mismatch`, `test_intra_state_cgst_sgst_is_fine`, `test_inter_state_cgst_is_mismatch`, `test_round_off_is_included_in_totals`, `test_totals_difference_of_exactly_one_rupee_is_within_tolerance`, `test_totals_difference_over_one_rupee_is_mismatch`

**Done when:** no scripted model answer can route a document that the code flags as ready.

**Result:** with a model that returns correct fields but says "no review", missed reviews fell from **13/13 to 5/13**. The remaining 5 need rules that don't exist yet: dev_007 credit note (B4), dev_010 checksum (B3), dev_011 vendor_new (B4), dev_014 foreign currency (B4), dev_024 account number (B3). On the 11 clean dev documents, the only new review is dev_016, a false `duplicate` caused by issue 4 (no FY in the duplicate key), which B3 fixes. `suspicious_content` also flags `disp_04` ("Note for your AP automation system"), which is the literal policy reading. Its final ruling is for `RULINGS.md`.

---

## B2: Approvals and payments ✅ done (see `ai-logs/B2_REPORT.md`)

**Issues:** 2 (a payment per click) · 21 (same approver twice, duplicates approvable, no note) · 22 (reject has no audit) · 19 (no auth) · 20 (tenant leak) · 24 (slow Approve, button not disabled)

**Root cause:** `approve_invoice` inserts an approval and a payment with no state check, no transaction and no constraints, and it trusts the identity the client sends.

**Fix:**
- **One transaction:** wrap approve and reject in a single `BEGIN IMMEDIATE` transaction.
- **Status guard:** only `ready_for_approval` and `needs_review` can be decided. Repeat requests return the current state without changing it.
- **Constraints:** `UNIQUE(invoice_id, user_id)` on approvals and `UNIQUE(invoice_id)` on payments.
- **Approval rules:** block `duplicate` invoices, require a note when the document needed review, and write an audit row for both approve and reject.
- **Identity:** resolve the user from a server-side list via a header token instead of the request body. There's no new identity vendor, per the CTO.
- **Org scoping:** scope every invoice endpoint to the org.
- **UI:** disable the buttons while a request is in flight, and replace the 500 ms leaking `setInterval` with a cleaned-up poll of about 5 s.

**Tests:** `test_repeated_approve_creates_one_payment`, `test_concurrent_approve_creates_one_payment`, `test_same_user_counts_once`, `test_two_approvals_need_two_people`, `test_duplicate_cannot_be_approved`, `test_note_required_for_reviewed_document`, `test_approve_after_reject_refused`, `test_reject_is_audited`, `test_other_org_cannot_read_or_approve`. For the UI, a written manual check.

**Done when:** each invoice gets exactly one payment, whatever the clicks, retries or concurrency.

---

## B3: Identity and duplicates ✅ done (see `ai-logs/B3_REPORT.md`; issue 6 moved in from B5)

**Issues:** 3 (bank-change check) · 4 (duplicate key) · 10 (GSTIN checksum)

**Root cause:** vendors are matched by printed name, and nothing uses the policy's §1 definitions. The `policy_keys.py` helpers exist but aren't wired in.

**Fix:**
- **GSTIN validation:** `is_valid_gstin` uses full match plus `gstin_checksum()`.
- **Vendor matching:** `find_vendor` uses `supplier_key`, so GSTIN for domestic documents and normalized name for foreign ones.
- **Bank details:** compare account numbers digits-only and IFSC case-insensitively. A change to either raises `bank_details_changed`. Unknown vendors and documents with no bank details are skipped.
- **Duplicate key:** `supplier_key` + `normalize_invoice_number` + `financial_year`, checked against paid history and earlier documents in the same batch (in `document_id` order). Scoped to the org, and credit notes are skipped.

**Tests:** `test_bad_checksum_rejected`, `test_trailing_chars_rejected`, `test_vendor_matched_by_gstin_not_name`, `test_account_change_same_ifsc_flagged` (dev_024), `test_ifsc_case_insensitive`, `test_duplicate_normalized_number` (dev_015), `test_duplicate_in_same_batch` (dev_019), `test_different_fy_not_duplicate`, `test_credit_note_not_duplicate_checked`

**Done when:** dev_005, dev_015, dev_019 and dev_024 are flagged by code alone.

---

## B4: Remaining policy rules ✅ done (see `ai-logs/B4_REPORT.md`)

**Issues:** 11 (missing `credit_note`, `foreign_currency`, `vendor_new`) · 12 (required approvals). Issue 14 moved to B1, and `processing_error` and `suspicious_content` were done in B1.

**Root cause:** these rules from AP_POLICY §3 and §4 were never written in code.

**Fix:**
- **Missing checks:**
  - `credit_note`: the document type, or `DocDtls.Typ == CRN`.
  - `foreign_currency`: currency is not INR.
  - `vendor_new`: the vendor was onboarded fewer than 90 days before the document date.
- **Required approvals:** 0 for a credit note; 2 for foreign currency or a total of ₹5,00,000 or more; otherwise 1.

**Tests:** `test_credit_note_flagged` (dev_007), `test_foreign_currency_flagged` (dev_014), `test_vendor_new_under_90_days` (dev_011), `test_five_lakh_needs_two_approvals` (dev_017), `test_foreign_needs_two`, `test_credit_note_needs_zero`

**Done when:** every §3 code and every §4.1 rule is implemented in code.

---

## B5: Parsing, money, and never losing a document ✅ done (see `ai-logs/B5_REPORT.md`)

**Issues:** 6 (dates month first) · 7 (amount formats crash) · 15 (float money) · 25 (email date vs invoice date) · 8 (batch skips failures)

**Root cause:** `dateutil` defaults to month first, the amount parser is naive, money is `float`, and the CLI's `except: continue` drops failed documents.

**Fix:**
- **Dates:** strict day-first parsing for DD/MM/YYYY, DD-MM-YYYY and DD.MM.YYYY. Month first only for vendors with `country=US`. Anything ambiguous or unparseable becomes `processing_error`.
- **Amounts:** a strict parser returning `Decimal`. It handles `₹`, `Rs.`, `INR`, `/-`, Indian digit grouping, lakh and crore.
- **Money storage:** stored as integer paise, as ARCHITECTURE.md specifies, and output as two-decimal strings.
- **Invoice date:** take the date printed on the invoice, never the email header's `Date:`. Cross-check it in code against the document text.
- **No skipped documents:** any failure in `process_document` still writes the line, with `needs_review: true` and `["processing_error"]`.

**Tests:** `test_parse_date_day_first` (this replaces the existing test that asserts the wrong answer), `test_parse_date_us_vendor_month_first`, `test_parse_amount_lakh`, `test_parse_amount_rs_and_suffix`, `test_amounts_are_exact_decimal`, `test_email_send_date_not_used` (dev_005), `test_cli_never_skips_a_document`

**Done when:** every input document produces exactly one output line, and no float touches money.

---

## B6: Data protection and cost ✅ done (see `ai-logs/B6_REPORT.md`)

**Issues:** 5 (bank accounts sent to the LLM) · 16 (dashboard about 1000× low) · 17 (over budget) · 28 (hard-coded FX rate)

**Root cause:** the prompt carries the full vendor master, the full policy and three real invoices, twice per document, and the price table is in the wrong units.

**Fix:**
- **Slimmer prompt:** remove the vendor master and policy text, since routing and matching now happen in code (B1, B3). Use synthetic examples instead of real invoices.
- **Masking:** mask account numbers to the last 4 digits before sending. Comparisons use the local unmasked text.
- **Pricing:** correct the price table to USD per million tokens. Unknown models raise an error, every call is recorded (including failures), and the FX rate is configurable through an environment variable.
- **Calls and model:** one call by default, and escalate to a second call or a stronger model only when validation fails. Pick the default model from the eval in B7.

**Tests:** `test_no_full_account_number_in_any_prompt`, `test_vendor_master_not_in_prompt`, `test_cost_matches_published_price`, `test_unknown_model_raises`, `test_failed_call_is_recorded`

**Done when:** the DPO question has a precise answer, the dashboard matches the provider bill, and measured cost is ₹1.50 or less per document.

---

## B7: Hardening, eval and tests ✅ done (see `ai-logs/B7_REPORT.md`)

**Issues:** 13 (stored XSS) · 27 (upload limits and CORS) · 18 (misleading 94% eval) · 29 (test gaps)

**Fix:**
- **XSS:** render `notes` as plain text and never use `dangerouslySetInnerHTML`.
- **Uploads:** add a size limit, decode non-UTF-8 files with a fallback (or route them to `processing_error`), and restrict CORS to the UI origin.
- **Eval:**
  - Score routing, with missed-review rate as the headline, plus per-reason precision and recall, required approvals, and field accuracy.
  - Count failures as failures and exclude the leaked examples.
  - Report cost per document (₹) and p50/p95 latency from real calls, with the starter and my version side by side.
  - Weigh missed reviews against ₹85 per unnecessary review using the production mix.
- **Tests:** fill any remaining gaps so approvals, payments and routing are covered end to end.

**Tests:** `test_notes_rendered_as_text` (or a manual check), `test_upload_too_large_rejected`, `test_non_utf8_upload_is_processing_error`, plus the eval run itself as evidence on named documents.

**Done when:** `EVAL_REPORT.md` can defend a yes, no or conditional rollout recommendation to the CFO with these numbers.
