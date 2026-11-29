# B5: Parsing and money

> **Goal:** every printed amount form in AP_POLICY §1 parses exactly, money is never binary floating point, and a date is accepted only in the vendor's own day/month order.
> **Status:** ✅ done. Evidence is in [`../evidence/b5/`](../evidence/b5/).

## At a glance

| | Before (B4, `2b14705`) | After B5 |
|---|---|---|
| 14 printed amount forms ([log](../evidence/b5/amount_parsing_before_after.txt)) | **9 crash** (`Rs.`, `Rs`, `/-`, `Rs. …/-`, lakh, crore, `$`, `USD`, `(0.40)`) | **all parse**, as exact `Decimal` |
| Money in checks | float, with `round()` hacks | `Decimal` end to end |
| Money stored | `REAL` | **integer paise** (`*_paise`, `payments.amount_paise`); REAL kept as a display copy |
| Live dev_018 (`"Rs 14800.00"`) | `processing_error`, 2 approvals | fixed: replay of the exact live reply routes `['vendor_unknown']`, 1 approval |
| Code alone, 24 dev documents | 0/13 missed, 24/24 exact | **0/13 missed, 24/24 exact** (unchanged) |
| Full suite | 357 pass | **398 pass** ([log](../evidence/b5/tests_after_b5.txt)) |

## Issues

### 7 · Common amount formats crash the parser
- **Problem:** `parse_amount` stripped only `₹`, `INR` and commas, then called `float()`. `Rs. 1,200.00`, `34,220/-`, `₹1.2 lakh` (dev_005's subtotal) and `$1,298.00` all raised errors. On the B4 live run, Opus wrote dev_018's unit price as `"Rs 14800.00"`, so the document became a `processing_error` and got the wrong approval count.
- **Fix:** a strict `parse_money` returning `Decimal`. It handles:
  - the marks `Rs`, `Rs.`, `INR`, `₹`, `$`, `USD`, `EUR`, `GBP`;
  - Indian grouping and a `/-` suffix;
  - lakh, lakhs, lac, crore and Cr;
  - negatives written `-0.40` or `(0.40)`;
  - JSON numbers, taken as their exact text (`1789.2` stays `1789.2`).

  Letter codes must stand alone, so the "rs" in "crores" isn't stripped. Text that isn't an amount still raises an error, so it becomes `processing_error` rather than a silent zero. Quantities with units ("12 NOS") are read leniently, since they don't drive routing.
- **Proof:** 20 printed forms parse exactly and 7 non-amounts are rejected (`test_printed_amounts_parse_exactly`, `test_text_that_is_not_an_amount_is_an_error`). The replay of dev_018's live reply now routes `['vendor_unknown']` with 1 approval (`test_live_dev_018_reply_is_processed`). dev_005 with `₹1.2 lakh` copied as printed no longer errors.

### 15 · Money is float everywhere
- **Problem:** the model, checks, `REAL` columns and payment amount were all binary floats. ARCHITECTURE.md promised integer paise, and AP_POLICY §1 says "never store or compare them as binary floating point". The totals check needed a `round()` hack to work at all.
- **Fix:**
  - **In memory:** `Invoice` and `LineItem` money is `Decimal`, and the totals check is exact (`|diff| ≤ Decimal("1.00")`).
  - **Storage:** new integer columns `subtotal_paise … total_paise`, and `payments.amount_paise`, which is what treasury would read.
  - **Output:** the batch contract and stored line items are exact two-place strings (`"17400.00"`, `"-0.40"`, quantity `"12"`).
  - **Compatibility:** the old `REAL` columns stay as a display copy for the UI. Databases created before B5 gain the new columns on start, and old rows fall back to the `REAL` copy.
  - **A new guard:** a document with no readable total can't be approved (409), because there's no amount for a payment instruction.
- **Proof:**
  - dev_001 stores `(2345800, 178920, -40)` paise, and `1,00,00,000.07` stores `1000000007` (`test_amounts_are_stored_as_integer_paise`, `test_large_amount_keeps_every_paisa`).
  - The payment row has `amount_paise = 2345800`.
  - The contract line is `"19880.00", "1789.20", "-0.40", "23458.00"`.
  - A B4-era database opens and is migrated ([log](../evidence/b5/migration_from_b4_database.txt)).
  - Mixing float into money now raises a `TypeError`. That surfaced in 5 old tests, which now build `Decimal`s.

### 25 · A date accepted in either day/month order (finished)
- **Problem:** B1's grounding ignored email headers (so the send date can't be used), but accepted a numeric date in **either** order. A model reading Indian `03/04/2026` as 4 March, a different FY, would pass.
- **Fix:** a numeric date must appear in the vendor's own order: day-first for Indian vendors, month-first for US vendors (B3's rule). ISO and named-month forms are unambiguous and still accepted.
- **Proof:** see `test_day_first_vendor_date_must_be_printed_day_first`, `test_month_first_vendor_date_must_be_printed_month_first`, and `test_model_misreading_the_date_order_goes_to_review` (dev_015 with ISO `2026-02-04` is flagged `not found in document: invoice_date`).

## Live batch: 24 dev documents, `claude-opus-5-5`

Not run separately. The live budget is limited, so B5 is measured live together with B6: B6 shrinks the prompt, which makes every run much cheaper, so there's no point paying for a full-price run first. See `B6_REPORT.md`. B5's live failure (dev_018) is covered by `test_live_dev_018_reply_is_processed`, which replays that exact reply.

## Decisions to review
- **Exact money is kept alongside the `REAL` copy, not replacing it.** Rebuilding the table to change column types would have touched every query and the UI for no routing benefit. Everything that matters (checks, payment instruction, contract output) uses the exact values.
- **The UI formats exact strings with JavaScript numbers.** That's for display only; the server's paise are the record.
- **Quantities are lenient, amounts strict.** A quantity of "2,000 kg" is read as 2000; an amount that isn't one fails the document.

## Not covered by B5
- **Cost and latency, and bank accounts in the prompt** are B6.
- **Your `stash@{0}`** (a separate parsing rewrite) was left untouched, as asked. It now overlaps with this batch, so drop it or reconcile it deliberately.
