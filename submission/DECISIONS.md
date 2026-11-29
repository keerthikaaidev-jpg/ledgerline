# Decisions

## Architecture

**The model extracts; code decides.** This is the v0.1 design principle, restored after v0.3 moved the policy into the prompt.

- **The model's job.** It copies fields off one document into a fixed JSON shape, as printed. It may *suggest* review codes. It never sees the vendor master, the payment history, the policy text or other invoices.
- **Code's job.** Every AP_POLICY §3 rule and §4.1 approval count is a deterministic check in `validation.py`.
  - **Routing:** the code findings ∪ valid model codes. The model can add a reason, never remove one, and its `requires_review` is ignored.
  - **Supplier identity:** vendors are matched by GSTIN (domestic) or cleaned legal name (foreign).
  - **Duplicates:** the key is GSTIN + normalized number + FY.
  - **Money:** exact `Decimal`, stored as integer paise.
  - **Dates:** day-first, or month-first for US vendors.
- **Grounding.** Every value that drives routing (GSTIN, number, date, total, account, IFSC, currency) must appear in the document itself, in the vendor's date order, and email headers don't count. If it doesn't, the document goes to review as `processing_error`, and one retry goes to a stronger model.
- **Prompt and output design.**
  - **The call:** one call per document, effort `low`, a 1,536-character instruction listing fields and codes. That's 14× smaller than v0.3, which sent its prompt twice.
  - **Parsing:** output is parsed tolerantly (code fences, prose) but type-checked strictly. A missing total, number or date, an unknown document type, or a malformed list is a `processing_error`.
- **Hostile documents.**
  - **Delimited:** the text is wrapped in `<document>` and marked as untrusted.
  - **Checked in code:** `suspicious_content` is detected on the raw text, after undoing disguises (Unicode tricks, entities, URL encoding, zero-width characters, look-alike letters, spaced-out words).
  - **Never trusted for decisions:** markup is never rendered as HTML in the UI, and nothing in a document can change a decision, because decisions are code.
- **What leaves Meridian.** Only the document text, with every account-like number masked to its last four digits (§5.1), plus the fixed instruction. No vendor master, payment history, policy text or other invoices. GSTINs, names, addresses, amounts and IFSCs printed on the document are still sent, because the task needs them.
- **Approvals.** Each approve or reject runs in one `BEGIN IMMEDIATE` transaction, with unique indexes on payments and approvals. The approver, role and org come from a server-side token, never the request. Every decision is audited.
- **Never lose a document.** Any failure (provider outage, bad output, unparseable value, a bug in a check, the cost cap) still writes the document's line, routed to review.

## Part 4: what I went deep on, and why

**B, survive production**, because it decided whether Meridian can turn Ledgerline on at all. On today's models the starter produced **0 of 24 predictions**: every document crashed on fenced JSON and was silently skipped. It cost ≈ ₹10 per document at ≈ 25 s, against a budget of ₹1.50 and 10 s. Evidence-linked review (A) only matters once documents get through reliably and cheaply.

- **The cheapest model that's good enough.** On 24 live dev documents ([B6](ai-logs/B6_REPORT.md)), comparing Haiku 5.5, Sonnet 5.5 and Opus 5.5:

  | Model | Missed | Extra | Exact | ₹/doc | p95 |
  |---|---|---|---|---|---|
  | **Haiku 5.5** | **0/13** | **0/11** | **24/24** | **0.048** | **4.7 s** |
  | Sonnet 5.5 | 0/13 | 1/11 | 21/24 | 0.54 | 9.7 s |
  | Opus 5.5 | 0/13 | 0/11 | 24/24 | 1.40 | 6.5 s |

  A second Haiku run gave the same result. Haiku is enough because code makes every decision, and the model only copies fields.
- **Escalation when validation fails.** If the output is unusable, or a routing value isn't printed in the document, the document gets one retry on `LEDGERLINE_ESCALATION_MODEL` (Opus). On the final run that happened 0 times, so it cost nothing.
- **Working through an outage.** When the provider ran out of credit mid-run, all 24 documents were still written, and every unprocessed one went to review. None was routed as ready. I didn't add a second provider (the CTO ruled out new vendors this quarter), so an outage moves work to AP rather than failing over.
- **Within budget.** About ₹144 a month at 3,000 documents, against ₹4,500 allowed. A `--max-cost-usd` cap stops a batch's spend without dropping documents.
- **Hostile documents throughout:** see Architecture.

## Why I didn't use a local (offline) model

**A local model isn't free. It moves the cost from a per-token bill to a machine Meridian would have to buy or rent, power and run. On the measured numbers, the hosted model is already cheaper than any GPU machine is likely to be:**

- **The hosted bill is tiny and only grows with volume.** Claude Haiku 5.5 measured ₹0.048 per document live (24 dev documents, two runs; `ai-logs/B6_REPORT.md`). At 3,000 documents a month (PRODUCT_BRIEF) that's ≈ ₹144 a month, against the CTO's ceiling of ₹1.50 × 3,000 = ₹4,500. A GPU machine costs the same whether it processes 3,000 documents or none, and it has to be sized for the month-end peak of about 400 documents a day (PRODUCT_BRIEF), not the average. To pay off, all of its hardware or rental, power and upkeep would have to cost less than ≈ ₹144 a month.
- **It's new infrastructure, which the CTO ruled out this quarter:** "No new infrastructure this quarter: no new databases, queues or vendors" (STAKEHOLDER_THREAD). A GPU server is new infrastructure.
- **Meridian has nobody to run it.** "Meridian doesn't have a developer" (Ravi, STAKEHOLDER_THREAD). A self-hosted model needs someone to install, patch, monitor and upgrade it. The hosted API needs a key.
- **The data-protection reason for going local is already met.** Account numbers are masked to their last four digits before anything is sent (AP_POLICY §5.1). The vendor master, payment history and other invoices are no longer sent at all (§5.2): 0 vendor accounts in any prompt, down from 1,110 (`ai-logs/B6_REPORT.md`). Keeping the remaining document text in-house would be a further gain, not a requirement of the written policy.
- **It wouldn't improve what matters.** Routing is decided by code. On the dev set the hosted model already gives 0/13 missed reviews and 24/24 exact reasons, so a local model can only match that, not beat it.

**What I did not do: I didn't measure a local model's accuracy or speed on this machine, so I make no claim about either.** The README allows one ("Report its quality honestly, next to whatever you would recommend for production"), and Ledgerline supports one without code changes: `LLM_PROVIDER=openai_compat`, `OPENAI_BASE_URL=http://localhost:11434/v1` for Ollama, and `LEDGERLINE_PRICE_PER_MTOK=0,0` so the cost check accepts it. **If Meridian later must keep documents fully in-house, run the same evaluation on it (`python eval/run_eval.py`) and switch only if it also gives 0 missed reviews within the 10-second p95.**

## Replies to stakeholders

### Anita Rao, CFO

### Farhan Sheikh, Head of AP

### Deepak Menon, CTO

### Priya Natarajan, Data Protection Officer

### Sunil Joshi, Finance Controller

### Ravi Kulkarni, contractor

## Policy changes I propose

To the Finance Controller. None of these is in effect; where code exists, it is off by default behind a flag.

1. **Hold bank-detail changes until a call-back.**
   - *Change:* `bank_details_changed` blocks approval until an approver records a call-back to the number already on file.
   - *Why:* the ₹3.8 lakh loss, and Farhan's request.
   - *Cost:* a verified-phone field in the vendor master, plus one call per change (a few a month).
2. **Narrow `suspicious_content`.**
   - *Change:* count text that tries to change routing, approvals or checks, and any markup. A courtesy note addressed to automation (disp_04) doesn't count.
   - *Why:* fewer pointless reviews, at about ₹85 each.
   - *Risk:* a cleverer injection worded as a courtesy note. The model's own flag remains as a second layer.
3. **Treat a "revised" invoice that reuses a paid number (disp_02) as a duplicate** until a credit note for the original arrives.
   - *Why:* otherwise a revision is an easy route to being paid twice.
   - *Cost:* the vendor has to issue a credit note.
4. **Review a document dated after it was received (disp_06).**
   - *Why:* a future date can push the invoice outside the `vendor_new` window, and here the vendor is 39 days old at receipt.
   - *Cost:* rare, only those documents.
5. **Check line arithmetic (disp_05):** quantity × rate must equal the line amount within ₹1, under `totals_mismatch`.
   - *Why:* a wrong line hidden inside a correct-looking subtotal is overbilling.
   - *Cost:* a few reviews.
6. **Don't auto-correct GSTINs (the CFO's request, disp_01).** Instead, show the reviewer the nearest vendor GSTIN.
   - *Why:* a one-character OCR fix is also exactly what a look-alike vendor needs.
   - *Cost:* those documents stay in review.
7. **Straight-through processing under ₹10,000: not yet.**
   - *Change:* keep §4.3 ("no automatic approval"). Revisit after three months of monthly random audits of 200 documents with zero missed reviews.
   - *Why:* 24 dev documents can't show a miss rate near zero.
   - *Cost:* ≈ ₹85 × 1,200 documents a month until then.
8. **No approval without a readable total.** A `processing_error` document can only be rejected or corrected, never approved. Code already enforces this; the policy should say so.

Align items 2–6 with `RULINGS.md` once the rulings are written.
