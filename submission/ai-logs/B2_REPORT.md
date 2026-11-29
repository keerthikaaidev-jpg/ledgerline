# B2 report: approvals and payments

**Batch goal:** each approved invoice gets exactly one payment instruction, whatever the clicks, retries or concurrency. The AP_POLICY §4 approval rules are enforced on the server, by the authenticated user.

**Status:** done. 236 tests pass. The 28 new approval tests give 27 failures against the B1 commit (`3550030`), and the frontend builds.

Evidence files are in [`evidence/b2/`](evidence/b2/).

| # | Issue | Status |
|---|---|---|
| 2 | Every extra Approve click creates another payment | ✅ fixed |
| 21 | Same approver counted twice; duplicates approvable; no note required | ✅ fixed |
| 22 | Reject writes no audit record and can overwrite `approved` | ✅ fixed |
| 19 | No authentication; `user_id` comes from the request body | ✅ fixed: server-side token → user |
| 20 | Tenant leak: `GET /invoices/{id}` and approve/reject ignore the org | ✅ fixed |
| 24 | Approve is slow: a 500 ms poll that's never cleared, and the button isn't disabled | ✅ fixed |

---

## 2. One payment per click

**Issue.** `approve_invoice` inserted an approval and then, if `approvals >= required`, inserted a payment, on every request. There was no status check, no transaction and no unique constraint. The starter, run before B1: three Approve clicks on `dev_001` gave `approvals: 1, 2, 3` and **3 payment rows of ₹23,458.00**. Approving after a reject added a **4th**. That matches the AP Lead's report: "clicking Approve sometimes creates two payment entries".

**Solution.**
- **Serialised decisions:** approve and reject live in `decisions.py`, and each runs in one `BEGIN IMMEDIATE` transaction. SQLite's write lock makes concurrent decisions run one after another, so two requests can't both see "not yet approved".
- **One payment, created once:** the status is checked inside the transaction. The payment is created only on the transition to `approved`, with `INSERT OR IGNORE`. Repeat requests return the current state and `payment_created: false`.
- **Enforced in the database too:** unique indexes `payments(invoice_id)` and `approvals(invoice_id, user_id)`. Existing database files get them on start. If one already holds duplicates, the API logs an error instead of deleting payment records.
- **Wait, don't fail:** a 30 s SQLite busy timeout makes concurrent requests wait for the lock rather than fail.

**Proof.**
- **Tests:** `test_repeated_approve_creates_one_payment` (3 clicks give `payment_created` [True, False, False] and 1 row), `test_concurrent_approvals_create_one_payment` (16 parallel requests from two approvers give 1 row; it passed 10 out of 10 repeated runs), `test_payment_uniqueness_is_enforced_by_the_database`, `test_payment_amount_is_the_invoice_total`.
- **Against a running server** ([evidence](evidence/b2/e2e_live_server.txt)): 10 simultaneous Approve requests from Kavya and Sunil returned all 200, with **1** `payment_created: true` and **1** payment row.

## 21. Approval rules (AP_POLICY §4.1–4.5)

**Issue.** Every POST counted as an approval, so one person could satisfy a two-approval invoice alone. Duplicates, rejected documents and credit notes could be approved. No note was required.

**Solution.**
- **Distinct people (§4.2):** approvals are counted per distinct user.
- **Never zero approvals (§4.3):** the required number is never below 1, because there is no automatic approval.
- **Refused with 409:**
  - `duplicate` invoices (§4.4);
  - credit notes, which can't be approved for payment (§2);
  - rejected documents.
- **Refused with 422:** approving a document that needed review with an empty note (§4.5).

**Proof.** Tests: `test_same_user_twice_counts_once`, `test_two_approvals_need_two_people`, `test_zero_required_still_needs_one_human_approval`, `test_duplicate_cannot_be_approved`, `test_credit_note_cannot_be_approved_for_payment`, `test_approve_after_reject_is_refused`, `test_note_required_for_reviewed_document`, `test_note_optional_for_ready_document`. On the running server, approving a duplicate returned `409 "Duplicate invoices can't be approved; reject it instead (AP policy 4.4)"`.

## 22. Reject and the audit log (AP_POLICY §4.7)

**Issue.** Reject was a bare `UPDATE … SET status='rejected'`: no record of who or why, no 404, and it could overwrite an approved invoice whose payment had already been created.

**Solution.** A new `audit_log` table records who, when, which document, the action and the note, for every approve and reject. Rejecting an approved invoice returns 409, because its payment instruction already exists. Repeating a reject is idempotent and isn't logged twice. Refused attempts aren't recorded as decisions.

**Proof.** Tests: `test_approvals_and_rejections_are_audited`, `test_reject_after_approve_is_refused`, `test_repeated_reject_is_idempotent`, `test_refused_attempts_are_not_recorded_as_decisions`. On the running server, rejecting the approved invoice returned 409, and `audit_log` held exactly `[(1, 'kavya.iyer', 'approve', 'ok')]`.

## 19. Identity

**Issue.** The approver was whatever `user_id` the browser sent, and the UI hard-coded `kavya.iyer`. Anyone could approve as anyone.

**Solution.**
- **Tokens:** `auth.py` resolves `Authorization: Bearer <token>` against a server-side user list (`LEDGERLINE_USERS_FILE`, JSON). This is no new infrastructure, per the CTO, and tokens are compared in constant time.
- **Roles:** `approver` may approve and reject; `clerk` may upload and view.
- **Ignored fields:** `user_id` in the body is still accepted for old clients, but ignored.
- **`/api/me`:** reports the signed-in user.
- **Development users:** `backend/users.dev.json` holds fictional development-only users. Production uses its own file outside the repository.

**Proof.** Tests: `test_requests_without_a_valid_token_are_refused` (5 endpoints, missing or bad token give 401), `test_upload_without_a_token_is_refused`, `test_clerk_can_upload_but_not_decide` (403), `test_user_id_in_the_body_is_ignored`, `test_me_reports_the_authenticated_user`. On the running server, no token gave 401 and a clerk's approve gave 403.

## 20. Tenancy

**Issue.** The org came from an `X-Org-Id` header anyone could set. `GET /api/invoices/{id}` and approve/reject didn't check the org at all.

**Solution.** The org comes from the token. Every query is scoped to it, and another org's document returns 404, the same as a missing one, so its existence isn't revealed.

**Proof.** Tests: `test_other_org_cannot_read_or_decide`, `test_org_comes_from_the_token_not_a_header` (a spoofed `X-Org-Id` is ignored), `test_stats_are_scoped_to_the_org`.

## 24. Approve is slow, and double-clicks

**Issue.** `App.tsx` started `setInterval(listInvoices, 500)` in an effect with no cleanup. Under React StrictMode, and on every remount, another interval was added, so the API was polled several times a second. That slowed every request, including Approve, and slow responses are what invite double-clicks. The Approve button was never disabled.

**Solution.**
- **Polling:** one refresh every 5 s, cleared on unmount, skipped while a refresh is already running or the tab is hidden.
- **One decision at a time:** while a decision is in flight both buttons are disabled, and a ref blocks a second click even before React re-renders.
- **Clear feedback:** the server's refusal message is shown (for example "A note is required …"). Approve is disabled for clerks, for documents that can't be decided, and for reviewed documents without a note.
- **Who's signed in:** the header shows the user from `/api/me`.

**Proof.** `npm run build` (`tsc --noEmit && vite build`) passes. **Manual check** (`make dev`, signed in as `dev-kavya`):

| Step | Expected |
|---|---|
| Open the Network tab, leave the queue open | `GET /api/invoices` once per 5 s, not several per second |
| Upload `dev_001.txt`, double-click Approve quickly | Button shows "Working…" and disables; one POST; message "Approved. Payment instruction created." |
| Click Approve again on the same invoice | Button disabled (status approved) |
| Upload `dev_013.txt` (needs review) | Approve disabled until a note is typed; hint explains why |
| Upload `dev_001.txt` again (duplicate), type a note, click Approve | Message "Duplicate invoices can't be approved; reject it instead (AP policy 4.4)" |
| Run with `VITE_LEDGERLINE_TOKEN=dev-clerk` | Header shows "AP Clerk 1 · clerk"; Approve and Reject disabled |

The server enforces every rule even if the UI is bypassed. The UI only stops the browser from sending duplicate requests.

---

## Before and after

| | Before (B1 commit) | After B2 |
|---|---|---|
| `test_approvals.py` | 27 failed, 1 passed ([log](evidence/b2/tests_on_b1_commit.txt)) | 28 passed |
| Full suite | 207 passed | **236 passed** ([log](evidence/b2/tests_after_b2.txt)) |
| 3 Approve clicks on one invoice | 3 payment rows | 1 payment row |
| 10 concurrent Approve requests | (one row per request) | 1 payment row |
| Approve with no sign-in | allowed | 401 |

## What B2 does not cover

- **Real sign-in (SSO)** needs Meridian's identity provider. Tokens in a server-side file are the interim step, and the CTO ruled out new vendors this quarter.
- **Reversing an approved payment** (rejecting after approval) is refused rather than implemented. It needs a treasury workflow outside Ledgerline's scope.
- **`required_approvals` is still computed by the pipeline's old rule** (`> ₹5 lakh`, with foreign currency and credit notes ignored). B4 fixes the number, and B2 enforces whatever number is stored. Credit notes are already refused here.
- **CORS is still `*`, and the XSS in `notes` is still there.** Both are B7.
