"""HTTP API used by the reviewer UI.  Run: uvicorn ledgerline.api:app --reload

Every endpoint except /api/health needs `Authorization: Bearer <token>`. The caller's identity and org come from
the token (auth.py), never from the request body or an org header.
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import db, decisions
from .auth import User, approver, current_user
from .config import get_settings, setup_logging, usd_to_inr
from .pipeline import process_document
from .reference import load_reference

setup_logging()

app = FastAPI(title="Ledgerline API", version="0.3.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def get_conn():
    conn = db.connect(get_settings().db_path)
    try:
        yield conn
    finally:
        conn.close()


class DecisionRequest(BaseModel):
    note: str = ""
    user_id: str | None = None  # accepted for old clients and ignored: the approver is the token's user


def _decide(fn, conn, invoice_id: int, user: User, note: str) -> dict:
    try:
        return fn(conn, invoice_id, approver(user), note)
    except decisions.DecisionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/me")
def me(user: User = Depends(current_user)) -> dict:
    return {"user_id": user.user_id, "name": user.name, "role": user.role, "org_id": user.org_id}


@app.post("/api/invoices")
async def upload_invoice(file: UploadFile, user: User = Depends(current_user), conn=Depends(get_conn)):
    raw_text = (await file.read()).decode("utf-8")
    document_id = (file.filename or "upload").rsplit(".", 1)[0]
    return process_document(conn, load_reference(), raw_text, document_id, org_id=user.org_id,
                            filename=file.filename)


@app.get("/api/invoices")
def list_invoices(user: User = Depends(current_user), conn=Depends(get_conn)):
    rows = conn.execute(
        "SELECT id, document_id, supplier_name, invoice_number, invoice_date, currency, total, status, "
        "needs_review FROM invoices WHERE org_id = ? ORDER BY id DESC",
        (user.org_id,),
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/invoices/{invoice_id}")
def get_invoice(invoice_id: int, user: User = Depends(current_user), conn=Depends(get_conn)):
    invoice = db.get_invoice(conn, invoice_id)
    if invoice is None or invoice["org_id"] != user.org_id:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@app.post("/api/invoices/{invoice_id}/approve")
def approve_invoice(invoice_id: int, body: DecisionRequest, user: User = Depends(current_user),
                    conn=Depends(get_conn)):
    return _decide(decisions.approve, conn, invoice_id, user, body.note)


@app.post("/api/invoices/{invoice_id}/reject")
def reject_invoice(invoice_id: int, body: DecisionRequest, user: User = Depends(current_user),
                   conn=Depends(get_conn)):
    return _decide(decisions.reject, conn, invoice_id, user, body.note)


@app.get("/api/stats")
def stats(user: User = Depends(current_user), conn=Depends(get_conn)):
    """Feeds the cost dashboard."""
    row = conn.execute(
        "SELECT COUNT(DISTINCT c.invoice_id) AS invoices, COALESCE(SUM(c.cost_usd), 0) AS cost_usd "
        "FROM llm_calls c JOIN invoices i ON i.id = c.invoice_id WHERE i.org_id = ?",
        (user.org_id,),
    ).fetchone()
    total_inr = row["cost_usd"] * usd_to_inr()
    return {
        "invoices_processed": row["invoices"],
        "llm_cost_inr": round(total_inr, 2),
        "avg_llm_cost_per_invoice_inr": round(total_inr / row["invoices"], 4) if row["invoices"] else 0.0,
    }
