# Issue catalog, by batch

29 issues in 7 batches. The issue numbers match [`../ISSUES.md`](../ISSUES.md), and the plan is in [`../SOLUTION_PLAN.md`](../SOLUTION_PLAN.md).
**Key:** ✅ fixed · ◐ partly fixed · ⏳ planned

| Batch | Theme | Status | Report |
|---|---|---|---|
| B1 | Code decides routing | ✅ | [B1_REPORT](B1_REPORT.md) |
| B2 | Approvals and payments | ✅ | [B2_REPORT](B2_REPORT.md) |
| B3 | Identity and duplicates | ✅ | [B3_REPORT](B3_REPORT.md) |
| B4 | Remaining policy rules | ✅ | [B4_REPORT](B4_REPORT.md) |
| B5 | Parsing and money | ✅ | [B5_REPORT](B5_REPORT.md) |
| B6 | Data protection and cost | ✅ | [B6_REPORT](B6_REPORT.md) |
| B7 | Hardening and eval | ✅ | [B7_REPORT](B7_REPORT.md) |

---

## B1 · Code decides routing ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 1 | 🔴 | The LLM decides routing, so injection works | code ∪ model reasons; the model can only add |
| 23 | 🟠 | The verify pass overturns decisions | union of both passes' reasons |
| 26 | 🟢 | Model output unchecked (fences crash it) | strip fences, type-check every field |
| 8 | 🔴 | The batch silently skips failed documents | `processing_error` line, never skipped |
| 9 | 🔴 | Tax type compares `'27' == 27` | compare as strings |
| 14 | 🟠 | Totals ignore round-off and ₹1 tolerance | include round-off, ≤ ₹1.00 |
| 25 | 🟢 | The email send date is used as the invoice date | ◐ grounding ignores email headers (parsing is B5) |

## B2 · Approvals and payments ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 2 | 🔴 | Each extra click creates another payment | one transaction + unique payment index |
| 21 | 🟠 | Same approver twice; duplicates approvable; no note | distinct approvers; 409/422 guards |
| 22 | 🟠 | Reject has no audit and overwrites `approved` | `audit_log`; 409 after approval |
| 19 | 🟠 | No authentication | server-side token → user and role |
| 20 | 🟠 | Tenant leak | org comes from the token; every query scoped |
| 24 | 🟢 | Approve is slow; button not disabled | 5 s poll with cleanup; buttons lock |

## B3 · Identity and duplicates ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 3 | 🔴 | Bank change missed (IFSC only; vendor matched by name) | vendor by GSTIN; account digits-only + IFSC |
| 4 | 🔴 | Duplicate key wrong (raw name and number, no FY) | GSTIN + normalized number + FY, org-scoped |
| 10 | 🔴 | GSTIN checksum never checked | full match + Appendix A checksum |
| 6 | 🔴 | Indian dates parsed month first (moved from B5) | day-first; month-first for US vendors |

## B4 · Remaining policy rules ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 11 | 🔴 | `credit_note`, `foreign_currency`, `vendor_new` not in code | credit note read from the document; non-INR; onboarded < 90 days |
| 12 | 🔴 | Required approvals wrong (`>` 5 lakh; foreign and credit note ignored) | credit note 0; foreign or ≥ ₹5,00,000 → 2; else 1 |

## B5 · Parsing and money ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 7 | 🔴 | `Rs.`, `/-`, `lakh` crash the amount parser | strict `Decimal` parser for every policy form |
| 15 | 🟠 | Money is float everywhere | `Decimal` in checks; integer paise stored; exact contract strings |
| 25 | 🟢 | Email send date vs invoice date | headers excluded (B1) + date must match the vendor's day/month order |

## B6 · Data protection and cost ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 5 | 🔴 | Bank accounts sent to the LLM | no vendor master, policy or example invoices in the prompt; accounts masked to the last 4 |
| 16 | 🟠 | Cost dashboard about 1000× too low | published per-million prices; an unpriced model is refused |
| 17 | 🟠 | Over the ₹1.50/doc and 10 s budget | 1 call, prompt 14× smaller, effort low, escalation, cost cap: Haiku ₹0.048 / p95 4.7 s |
| 28 | 🟢 | FX rate hard-coded | `LEDGERLINE_USD_TO_INR` |

## B7 · Hardening and eval ✅

| # | Sev | Issue | Fix |
|---|---|---|---|
| 13 | 🔴 | Stored XSS via `notes` | rendered as plain text; a test scans the UI for raw-HTML rendering |
| 27 | 🟢 | Upload: non-UTF-8 gives 500; no size limit; CORS `*` | .txt/.eml/.json only, 1 MB limit, 422 for non-UTF-8; CORS limited to the UI origin |
| 18 | 🟠 | The 94% eval is misleading | routing-first eval; failures counted; starter metric reproduced (it can't run on current models) |
| 29 | 🟢 | Tests miss approvals, payments and routing | 46 → 529 tests |

**Severity:** 🔴 critical/high · 🟠 medium · 🟢 low
