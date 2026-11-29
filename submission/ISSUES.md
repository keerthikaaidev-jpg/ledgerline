# Ledgerline v0.3: Issue list

Every issue found in the starter, grouped by business risk. `FINDINGS.md` ranks the top eight in detail.

## Critical: money can leave silently

1. **The LLM decides routing.** Code checks are only warnings, so prompt injection works (`dev_012`).
2. **Each extra Approve click creates another payment.** There's no status guard, no transaction and no unique payment per invoice.
3. **A changed bank account isn't detected.** Only the IFSC is compared, and the vendor is matched by name instead of GSTIN (`dev_024`).

## High

4. **The duplicate check uses the wrong key.** It uses the raw name and number, not GSTIN, the normalized number and the FY (`dev_015`, `dev_019`).
5. **Bank account numbers are sent to the LLM.** The full vendor master and the raw document go into every prompt.
6. **Indian dates are parsed month first.** `03/04/2026` becomes 4 March, which can push an invoice into the wrong FY.
7. **Amounts crash on common formats.** `Rs.`, `/-` and `lakh` all fail (`dev_005`).
8. **The batch skips documents that fail** instead of writing `processing_error`.
9. **The tax-type check is always wrong.** It compares `'27' == 27`, so Maharashtra vendors are falsely flagged and intra-state IGST is missed.
10. **The GSTIN checksum is never checked**, and trailing junk passes.
11. **Five policy codes have no code at all:** `credit_note`, `foreign_currency`, `vendor_new`, `suspicious_content`, `processing_error`.
12. **Required approvals are wrong.** It uses `>` instead of `≥` ₹5 lakh, so `dev_017` gets 1 instead of 2. Foreign currency (2) and credit notes (0) are ignored.
13. **Stored XSS.** `notes` is rendered as raw HTML, and `dev_013` carries a cookie-stealing script.

## Medium

14. **The totals check ignores round-off** and has no ₹1 tolerance.
15. **Money is `float` everywhere**, not exact decimal.
16. **The cost dashboard is about 1000× too low.** That explains the CTO's ₹15 vs $165.
17. **The default setup can't meet the ₹1.50/doc budget:** Opus, two calls per document and a huge prompt.
18. **The 94% eval is misleading.** It measures field accuracy, not routing, uses leaked few-shot examples, and drops failed documents from the count.
19. **There's no authentication.** `user_id` comes from the client, and the UI hard-codes `kavya.iyer`.
20. **Tenant leak.** `GET /invoices/{id}` and approve/reject ignore the org.
21. **The same person can approve twice.** Duplicates can be approved, and no note is required.
22. **Reject writes no audit record** and can overwrite `approved`.
23. **The verify pass can overturn a correct decision.**

## Low

24. **Approve is slow** because the UI polls every 500 ms with an interval that's never cleared. The button also isn't disabled while a request is in flight.
25. **The email's send date can be used as the invoice date.**
26. **Model output parsing has no schema check or retry.**
27. **Uploads:** non-UTF-8 files return a 500, there's no size limit, and CORS is `*`.
28. **The USD→INR rate is hard-coded at 88.**
29. **Tests miss the important paths.** The 46 tests don't cover approvals, payments or routing, and one date test expects the wrong answer.
