"""Approve and reject, enforcing AP_POLICY section 4 on the server.

Each decision runs in one BEGIN IMMEDIATE transaction: SQLite's write lock serialises concurrent requests, so two
clicks (or a click and a retry) can't both see "not yet approved" and both create a payment. Repeating a decision
is safe: it returns the current state and changes nothing. The unique indexes in db.py back this up.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

from .auth import User
from .parsing import to_paise

DECIDABLE = {"ready_for_approval", "needs_review"}


class DecisionError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@contextmanager
def _write_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.commit()  # close any implicit transaction so BEGIN IMMEDIATE starts a fresh one
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _load(conn: sqlite3.Connection, invoice_id: int, user: User) -> sqlite3.Row:
    row = conn.execute(
        "SELECT id, status, document_type, needs_review, review_reasons_json, required_approvals, total, "
        "total_paise FROM invoices WHERE id = ? AND org_id = ?",
        (invoice_id, user.org_id),
    ).fetchone()
    if row is None:  # another org's document is indistinguishable from a missing one
        raise DecisionError(404, "Invoice not found")
    return row


def _amount_paise(row: sqlite3.Row) -> int | None:
    """The payable amount in exact paise. Rows stored before B5 only have the REAL copy."""
    if row["total_paise"] is not None:
        return int(row["total_paise"])
    return None if row["total"] is None else to_paise(Decimal(str(row["total"])))


def _approvers(conn: sqlite3.Connection, invoice_id: int) -> set[str]:
    return {r[0] for r in conn.execute("SELECT user_id FROM approvals WHERE invoice_id = ?", (invoice_id,))}


def _audit(conn: sqlite3.Connection, invoice_id: int, user: User, action: str, note: str) -> None:
    conn.execute(
        "INSERT INTO audit_log (invoice_id, org_id, user_id, action, note) VALUES (?, ?, ?, ?, ?)",
        (invoice_id, user.org_id, user.user_id, action, note),
    )


def approve(conn: sqlite3.Connection, invoice_id: int, user: User, note: str) -> dict:
    note = (note or "").strip()
    payment_created = False
    with _write_transaction(conn):
        row = _load(conn, invoice_id, user)
        reasons = set(json.loads(row["review_reasons_json"] or "[]"))
        status = row["status"]
        # s4.1/4.3: the policy's number, but never fewer than one human approval.
        required = max(int(row["required_approvals"] or 0), 1)

        if status == "rejected":
            raise DecisionError(409, "This document was rejected and can't be approved")
        if status != "approved":
            if row["document_type"] == "credit_note" or "credit_note" in reasons:
                raise DecisionError(409, "Credit notes can't be approved for payment (AP policy 2)")
            if "duplicate" in reasons:
                raise DecisionError(409, "Duplicate invoices can't be approved; reject it instead (AP policy 4.4)")
            if status not in DECIDABLE:
                raise DecisionError(409, f"A document in status {status!r} can't be approved")
            if _amount_paise(row) is None:
                raise DecisionError(409, "This document has no readable total, so no payment instruction can be "
                                         "created; correct it or reject it")
            if row["needs_review"] and not note:
                raise DecisionError(422, "A note is required to approve a document that needed review "
                                         "(AP policy 4.5)")
            if user.user_id not in _approvers(conn, invoice_id):
                conn.execute("INSERT INTO approvals (invoice_id, user_id, note) VALUES (?, ?, ?)",
                             (invoice_id, user.user_id, note))
                _audit(conn, invoice_id, user, "approve", note)

        approvers = _approvers(conn, invoice_id)
        if status != "approved" and len(approvers) >= required:
            conn.execute("UPDATE invoices SET status = 'approved' WHERE id = ?", (invoice_id,))
            paise = _amount_paise(row)
            cur = conn.execute("INSERT OR IGNORE INTO payments (invoice_id, amount, amount_paise) VALUES (?, ?, ?)",
                               (invoice_id, paise / 100, paise))
            payment_created = cur.rowcount == 1
            status = "approved"

    return {"id": invoice_id, "approvals": len(approvers), "required_approvals": required, "status": status,
            "payment_created": payment_created}


def reject(conn: sqlite3.Connection, invoice_id: int, user: User, note: str) -> dict:
    note = (note or "").strip()
    with _write_transaction(conn):
        row = _load(conn, invoice_id, user)
        if row["status"] == "approved":
            raise DecisionError(409, "This invoice is already approved and its payment instruction created; "
                                     "it can't be rejected here")
        if row["status"] != "rejected":
            conn.execute("UPDATE invoices SET status = 'rejected' WHERE id = ?", (invoice_id,))
            _audit(conn, invoice_id, user, "reject", note)
    return {"id": invoice_id, "status": "rejected"}
