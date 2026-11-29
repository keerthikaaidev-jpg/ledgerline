# B2: Approvals and payments

> **Goal:** exactly one payment instruction per approved invoice, whatever the clicks, retries or concurrency. AP_POLICY §4 is enforced on the server, by the signed-in user.
> **Status:** ✅ done, in commit `b24fd82`. Evidence is in [`../evidence/b2/`](../evidence/b2/).

## At a glance

| | Before (B1 commit) | After B2 |
|---|---|---|
| `test_approvals.py` (28 tests) | 27 fail ([log](../evidence/b2/tests_on_b1_commit.txt)) | **28 pass** |
| Full suite | 207 pass | **236 pass** |
| 3 Approve clicks on one invoice | 3 payments | **1** |
| 10 simultaneous Approve requests (running server) | one per request | **1** ([log](../evidence/b2/e2e_live_server.txt)) |
| Approve with no sign-in / as a clerk | allowed | **401 / 403** |

## Issues

### 2 · Every extra click creates another payment
- **Problem:** each POST inserted an approval and, once over the threshold, a payment, with no state check and no transaction. On the starter, 3 clicks gave **3 payments of ₹23,458**, and approving after a reject gave a 4th.
- **Fix:** approve and reject run in one `BEGIN IMMEDIATE` transaction, which serialises concurrent requests. The payment is created only on the transition to `approved`. Unique indexes on `payments(invoice_id)` and `approvals(invoice_id, user_id)` back this up in the database.
- **Proof:** 16 parallel requests give 1 payment, stable over 10 out of 10 repeated runs. Against a running server, 10 simultaneous clicks gave 1 `payment_created`.

### 21 · The approval rules aren't enforced (§4.1–4.5)
- **Problem:** one person could approve twice and both counted. Duplicates, credit notes and rejected documents were approvable. No note was required.
- **Fix:** approvals count distinct users, with a minimum of 1. Duplicates, credit notes and rejected documents get 409. A reviewed document without a note gets 422.
- **Proof:** see `test_same_user_twice_counts_once`, `test_two_approvals_need_two_people`, `test_duplicate_cannot_be_approved` and `test_note_required_for_reviewed_document`.

### 22 · Reject has no audit and can overwrite `approved`
- **Problem:** reject was a bare `UPDATE`: no who, no why, and it could overwrite a paid invoice.
- **Fix:** an `audit_log` table records every approve and reject (who, when, document, note). Rejecting an approved invoice gets 409, and repeating a reject is idempotent.
- **Proof:** see `test_approvals_and_rejections_are_audited` and `test_reject_after_approve_is_refused`. On the server, `audit_log` held exactly the one real decision.

### 19 · No identity
- **Problem:** the approver was whatever `user_id` the browser sent, and the UI hard-coded `kavya.iyer`.
- **Fix:** a bearer token is looked up in a server-side user list (`LEDGERLINE_USERS_FILE`). `approver` may decide and `clerk` may only upload. `user_id` in the body is ignored.
- **Proof:** see `test_requests_without_a_valid_token_are_refused` (401), `test_clerk_can_upload_but_not_decide` (403) and `test_user_id_in_the_body_is_ignored`.

### 20 · Tenant leak
- **Problem:** the org came from a header anyone could set. `GET /invoices/{id}` and approve/reject ignored it.
- **Fix:** the org comes from the token. Every query is scoped to it, and another org's document returns 404.
- **Proof:** see `test_other_org_cannot_read_or_decide` and `test_org_comes_from_the_token_not_a_header`.

### 24 · Approve is slow, and double-clicks
- **Problem:** a 500 ms poll that was never cleared, so timers piled up and flooded the API. The button was never disabled.
- **Fix:** one 5 s poll with cleanup, skipped while busy or hidden. Buttons lock while a decision is in flight, and the server's refusal message is shown.
- **Proof:** `npm run build` passes, plus the manual check below.

## Manual UI check (`make dev`, token `dev-kavya`)

| Step | Expected |
|---|---|
| Watch the Network tab | `GET /api/invoices` every 5 s |
| Double-click Approve on `dev_001` | "Working…", one POST, then "Approved. Payment instruction created." |
| Open `dev_013` (needs review) | Approve disabled until a note is typed |
| Approve a re-upload of `dev_001` | "Duplicate invoices can't be approved…" |
| `VITE_LEDGERLINE_TOKEN=dev-clerk` | Header "AP Clerk 1 · clerk", buttons disabled |

## Not covered by B2
- **Real sign-in (SSO):** the server-side token file is the interim step, since the CTO ruled out new vendors this quarter.
- **Reversing an approved payment:** refused rather than implemented, because it needs a treasury workflow.
- **The `required_approvals` number** is still the old pipeline rule. B4 fixes the number, and B2 enforces whatever number is stored.
- **CORS `*` and the `notes` XSS** are B7.
