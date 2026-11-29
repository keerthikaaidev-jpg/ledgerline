# B3: Identity and duplicates

> **Goal:** know who the supplier really is, catch changed bank details and re-sent invoices, using the policy's own definitions (AP_POLICY §1, §3, Appendix A).
> **Status:** ✅ done. Evidence is in [`../evidence/b3/`](../evidence/b3/).

## At a glance

| | Before (B2 commit) | After B3 |
|---|---|---|
| `test_identity.py` + `test_parsing.py` | 21 fail, 5 error ([log](../evidence/b3/tests_on_b2_commit.txt)) | **all pass** |
| Full suite | 236 pass | **276 pass** ([log](../evidence/b3/tests_after_b3.txt)) |
| **Code alone**, 24 dev documents in batch order (model says "no review") | 5/13 missed, 1 extra | **3/13 missed, 0 extra** ([B2](../evidence/b3/offline_batch_code_only_b2.txt), [B3](../evidence/b3/offline_batch_code_only_b3.txt)) |
| Live batch, Opus | 1/13 missed (dev_015), 1 extra (dev_016), 21/24 exact | **0/13 missed, 0 extra, 24/24 exact** |

The 3 still missed by code alone are B4's rules: dev_007 credit note, dev_011 vendor_new, dev_014 foreign currency.

## Issues

### 10 · The GSTIN checksum is never checked
- **Problem:** `is_valid_gstin` used `.match` (prefix only) and never called `gstin_checksum()`. A wrong check character, or trailing junk, passed.
- **Fix:** the GSTIN is normalized, must fully match the format, and the check character must equal the Appendix A checksum.
- **Proof:** the policy's example `27AAPFU0939F1ZV` passes. These fail: dev_010's `06AAEFO3690B1ZL` (one digit off Orion Fasteners' `06AAEFO3390B1ZL`), disp_01's OCR misread `27AAKCS4B21M1ZW`, and trailing or leading junk. All 37 vendor-master GSTINs pass. See `test_invalid_gstins_are_rejected`.

### 3 · Bank change missed (IFSC only; vendor matched by name)
- **Problem:** the vendor was matched by **exact printed name**, so a copied name matched and a variant ("Pvt Ltd" vs "Pvt. Ltd.") didn't. Only the IFSC was compared, case-sensitively, so dev_024's new account at the same branch passed.
- **Fix:**
  - **Vendor match:** a domestic vendor is matched by **GSTIN alone**, a foreign vendor by its cleaned legal name (`policy_keys`).
  - **Bank check:** the account is compared digits-only and the IFSC case-insensitively. Either one changing raises `bank_details_changed`.
  - **Details with nothing on file:** bank details shown for a vendor with none on file count as a change.
- **Proof:** dev_024 (`…49999` vs `…45678`, same IFSC) is now flagged by code. A known name with a stranger's GSTIN gives `vendor_unknown`. `5020-0012 345678` / `zeph0001234` match the file. See `test_account_changed_with_same_ifsc_is_flagged` and `test_known_name_with_unknown_gstin_is_not_matched`.

### 4 · Duplicate key wrong (raw name and number, no FY)
- **Problem:** the check compared raw `supplier_name` and raw `invoice_number`, across every org, with no FY.
  - dev_015 (printed `SIS / 26-27 / 0018`) **missed** the paid `SIS/26-27/0018`.
  - dev_016 (`0007`, FY 2026-27) was **falsely** matched to a paid `0007` from FY 2025-26.
  - dev_019 was caught only by accident, as `vendor_unknown`.
- **Fix:**
  - **Key:** supplier key (GSTIN) + normalized number + FY, checked against `paid_invoices.csv` and earlier invoices in the same org, which in a batch means earlier `document_id`s.
  - **Credit notes:** they aren't checked and don't count as earlier invoices.
  - **Leading zeros:** they stay significant.
  - **Storage:** the key is stored on each invoice row (`supplier_key`, `invoice_number_norm`, `fiscal_year`) with an index.
- **Proof:** dev_015 and dev_019 are flagged `duplicate` by code, and dev_016 is no longer flagged. See `test_duplicate_of_paid_invoice_with_printed_spacing`, `test_same_number_in_a_different_fy_is_not_a_duplicate`, `test_duplicate_earlier_in_the_same_batch`, `test_another_orgs_invoice_is_not_a_duplicate` and `test_leading_zeros_are_significant`.

### 6 · Indian dates parsed month first (moved in from B5)
- **Problem:** `dateutil` defaults to month first, so `02/04/2026` became **4 Feb**: the wrong FY, which breaks the duplicate check for dev_015. The starter's own test asserted the wrong answer.
- **Fix:** strict day-first parsing for DD/MM/YYYY, DD-MM-YYYY and DD.MM.YYYY. Month first only for vendors whose master `country` is `US`, and ISO stays ISO. An impossible date raises an error; day and month are never swapped to make it fit.
- **Proof:** `03/04/2026` → 3 April; dev_014 (CloudNimbus, US) `04/03/2026` → 3 April; dev_005 `31/03/2026` → FY 2025-26. See `test_indian_dates_are_day_first`, `test_us_vendor_document_date_is_month_first` and `test_impossible_date_is_an_error_not_a_swap`. `test_parse_date_with_slashes` was corrected.

## Live batch: 24 dev documents, `claude-opus-5-5`

[Predictions](../evidence/b3/live_dev_batch_b3.jsonl) · [score](../evidence/b3/live_dev_batch_b3_score.txt)

| | B1 live run | B3 live run |
|---|---|---|
| Lines written | 24/24 | 24/24 (0 `processing_error`) |
| Missed reviews | 1/13 (dev_015) | **0/13** |
| Extra reviews | 1/11 (dev_016) | **0/11** |
| Exact reason sets | 21/24 | **24/24** |
| Invoice dates matching labels | not checked | 24/24 |
| Wrong `required_approvals` | 3 | 3: dev_007, 014, 017 (B4) |
| p50 / p95 latency | 23.3 s / 29.7 s | 24.4 s / 30.5 s (B6) |

**Caveats:**
- **Three reasons still come only from the model:** `credit_note` (dev_007), `vendor_new` (dev_011, dev_012) and `foreign_currency` (dev_014). Code alone misses them (3/13, see above) until B4.
- **dev_001–003 are the prompt's few-shot examples**, so they're leaked into this score (B7).
- **This is one run on Opus**, and model output varies between runs.

## Decisions to review
- **Bank details shown when none are on file → `bank_details_changed`.** The policy says "differs from the details on file". I read "nothing on file" as differing, which is the safer reading. It only affects vendors like CloudNimbus, which have no bank details in the master.
- **An unknown FY doesn't rule a match out.** If a date is missing, a same-supplier same-number invoice still counts as a duplicate (extra review rather than a missed duplicate).
- **Unknown foreign vendors default to day-first dates.** Month-first only applies to vendors in the master with `country = US`. Grounding (B1) accepts both orders, so the date is still checked as printed.
- **`disp_03` (Narmada, USD with a GSTIN)** is matched by name as a foreign document, per §1. That's a ruling for `RULINGS.md`.

## Not covered by B3
- **`credit_note`, `foreign_currency`, `vendor_new` and required approvals** are B4.
- **Amount parsing (`Rs.`, `/-`, lakh) and float money** are B5. Your stash `stash@{0}` was left untouched, as asked.
