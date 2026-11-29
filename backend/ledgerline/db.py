"""SQLite persistence."""
from __future__ import annotations

import json
import logging
import sqlite3

from .config import usd_to_inr

SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    filename TEXT,
    raw_text TEXT NOT NULL,
    document_type TEXT,
    supplier_name TEXT,
    supplier_gstin TEXT,
    invoice_number TEXT,
    invoice_date TEXT,
    currency TEXT,
    subtotal REAL,
    cgst REAL,
    sgst REAL,
    igst REAL,
    round_off REAL,
    total REAL,
    bank_account TEXT,
    ifsc TEXT,
    po_number TEXT,
    notes TEXT,
    line_items_json TEXT,
    warnings_json TEXT,
    needs_review INTEGER NOT NULL DEFAULT 0,
    review_reasons_json TEXT,
    required_approvals INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'ready_for_approval',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    user_id TEXT NOT NULL,
    note TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    amount REAL NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER REFERENCES invoices(id),
    document_id TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    latency_ms INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
-- AP_POLICY s4.7: approvals and rejections, with who, when, which document and the note.
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('approve', 'reject')),
    note TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

# AP_POLICY s4.2 one person approving twice counts once; s4.6 exactly one payment instruction. Enforced by the
# database as well as the API, so no code path can break them. Added as indexes so existing files get them too.
UNIQUE_INDEXES = [
    ("approvals_one_per_user", "approvals (invoice_id, user_id)"),
    ("payments_one_per_invoice", "payments (invoice_id)"),
]

log = logging.getLogger("ledgerline.db")


# Columns added after v0.3. CREATE TABLE IF NOT EXISTS won't add them to an existing database file.
MIGRATIONS = [
    ("invoices", "reason_sources_json", "TEXT"),  # B1: which reasons came from code, which from the model
    ("invoices", "supplier_key", "TEXT"),         # B3: AP_POLICY s3 duplicate key (supplier key,
    ("invoices", "invoice_number_norm", "TEXT"),  #     normalized invoice number, FY)
    ("invoices", "fiscal_year", "TEXT"),
    # B5: exact money as integer paise (ARCHITECTURE.md). The REAL columns remain as a display copy.
    *[("invoices", f"{name}_paise", "INTEGER") for name in ("subtotal", "cgst", "sgst", "igst", "round_off", "total")],
    ("payments", "amount_paise", "INTEGER"),
]


def connect(path: str) -> sqlite3.Connection:
    # timeout: concurrent approvals wait for the write lock instead of failing with "database is locked".
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for table, column, decl in MIGRATIONS:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    # B3: the duplicate check looks invoices up by this key once per document.
    conn.execute("CREATE INDEX IF NOT EXISTS invoices_duplicate_key "
                 "ON invoices (org_id, supplier_key, invoice_number_norm)")
    for name, target in UNIQUE_INDEXES:
        try:
            conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {target}")
        except sqlite3.IntegrityError:
            # An existing database already holds duplicates (for example double payments made by v0.3). Don't
            # delete payment records silently: report them. The API's own checks still prevent new ones.
            log.error("cannot add unique index %s: %s already contains duplicate rows; reconcile them",
                      name, target)
    conn.commit()
    return conn


def get_invoice(conn: sqlite3.Connection, invoice_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if row is None:
        return None
    inv = dict(row)
    for col in ("line_items_json", "warnings_json", "review_reasons_json"):
        inv[col.removesuffix("_json")] = json.loads(inv.pop(col) or "[]")
    inv["reason_sources"] = json.loads(inv.pop("reason_sources_json", None) or "{}")
    inv["needs_review"] = bool(inv["needs_review"])
    usage = conn.execute(
        "SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens), 0) AS input_tokens, "
        "COALESCE(SUM(output_tokens), 0) AS output_tokens, COALESCE(SUM(cost_usd), 0) AS cost_usd, "
        "COALESCE(SUM(latency_ms), 0) AS latency_ms FROM llm_calls WHERE invoice_id = ?",
        (invoice_id,),
    ).fetchone()
    inv["usage"] = {
        "llm_calls": usage["calls"],
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "cost_inr": round(usage["cost_usd"] * usd_to_inr(), 4),
        "latency_ms": usage["latency_ms"],
    }
    return inv
