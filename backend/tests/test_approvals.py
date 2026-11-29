"""B2: approvals and payments, enforced on the server (AP_POLICY section 4).

4.1 required approvals; 4.2 different people; 4.3 at least one human approval; 4.4 duplicates can't be approved;
4.5 a note when approving a reviewed document; 4.6 exactly one payment instruction; 4.7 an audit log.
"""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from ledgerline.api import app
from ledgerline.config import get_settings

DEV_001 = (get_settings().data_dir / "invoices" / "dev" / "dev_001.txt").read_text(encoding="utf-8")
SUSPICIOUS = DEV_001 + "\n<script>alert(1)</script>\n"  # B1 routes this to needs_review

USERS = [
    {"token": "tok-kavya", "user_id": "kavya.iyer", "name": "Kavya Iyer", "role": "approver", "org_id": "meridian"},
    {"token": "tok-sunil", "user_id": "sunil.joshi", "name": "Sunil Joshi", "role": "approver", "org_id": "meridian"},
    {"token": "tok-clerk", "user_id": "asha.clerk", "name": "Asha", "role": "clerk", "org_id": "meridian"},
    {"token": "tok-acme", "user_id": "eve.acme", "name": "Eve", "role": "approver", "org_id": "acme"},
]
KAVYA, SUNIL, CLERK, ACME = "tok-kavya", "tok-sunil", "tok-clerk", "tok-acme"


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def db_path(tmp_path, monkeypatch, fake_llm):
    users = tmp_path / "users.json"
    users.write_text(json.dumps({"users": USERS}), encoding="utf-8")
    monkeypatch.setenv("LEDGERLINE_USERS_FILE", str(users))
    path = tmp_path / "api.db"
    monkeypatch.setenv("LEDGERLINE_DB", str(path))
    return path


@pytest.fixture
def client(db_path):
    return TestClient(app)


def upload(client, text=DEV_001, name="dev_001.txt", token=CLERK) -> int:
    response = client.post("/api/invoices", headers=auth(token), files={"file": (name, text.encode(), "text/plain")})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def approve(client, invoice_id, token=KAVYA, note="checked", **body):
    return client.post(f"/api/invoices/{invoice_id}/approve", headers=auth(token), json={"note": note, **body})


def reject(client, invoice_id, token=KAVYA, note="wrong rate"):
    return client.post(f"/api/invoices/{invoice_id}/reject", headers=auth(token), json={"note": note})


def sql(db_path, query, *args):
    with sqlite3.connect(db_path) as conn:
        return conn.execute(query, args).fetchall()


def payments(db_path, invoice_id) -> int:
    return sql(db_path, "SELECT COUNT(*) FROM payments WHERE invoice_id = ?", invoice_id)[0][0]


def require(db_path, invoice_id, n):
    sql(db_path, "UPDATE invoices SET required_approvals = ? WHERE id = ?", n, invoice_id)


# ---- 4.6 exactly one payment instruction --------------------------------------------------------------

def test_repeated_approve_creates_one_payment(client, db_path):
    invoice_id = upload(client)
    results = [approve(client, invoice_id) for _ in range(3)]
    assert [r.status_code for r in results] == [200, 200, 200]
    assert all(r.json()["status"] == "approved" for r in results)
    assert [r.json()["payment_created"] for r in results] == [True, False, False]
    assert payments(db_path, invoice_id) == 1


def test_concurrent_approvals_create_one_payment(db_path):
    invoice_id = upload(TestClient(app))

    def click(i):
        return approve(TestClient(app), invoice_id, token=(KAVYA, SUNIL)[i % 2]).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(click, range(16)))
    assert set(codes) == {200}
    assert payments(db_path, invoice_id) == 1


def test_payment_uniqueness_is_enforced_by_the_database(client, db_path):
    invoice_id = upload(client)
    approve(client, invoice_id)
    with pytest.raises(sqlite3.IntegrityError):
        sql(db_path, "INSERT INTO payments (invoice_id, amount) VALUES (?, 1)", invoice_id)


def test_payment_amount_is_the_invoice_total(client, db_path):
    invoice_id = upload(client)
    approve(client, invoice_id)
    assert sql(db_path, "SELECT amount FROM payments WHERE invoice_id = ?", invoice_id) == [(23458.0,)]


# ---- 4.1 / 4.2 required approvals from different people ----------------------------------------------

def test_same_user_twice_counts_once(client, db_path):
    invoice_id = upload(client)
    require(db_path, invoice_id, 2)
    approve(client, invoice_id)
    second = approve(client, invoice_id)
    assert second.status_code == 200
    assert second.json()["approvals"] == 1
    assert second.json()["status"] != "approved"
    assert payments(db_path, invoice_id) == 0


def test_two_approvals_need_two_people(client, db_path):
    invoice_id = upload(client)
    require(db_path, invoice_id, 2)
    assert approve(client, invoice_id, token=KAVYA).json()["status"] == "ready_for_approval"
    result = approve(client, invoice_id, token=SUNIL).json()
    assert result["status"] == "approved"
    assert result["approvals"] == 2
    assert payments(db_path, invoice_id) == 1


def test_user_id_in_the_body_is_ignored(client, db_path):
    # The approver is whoever the token says, not what the browser claims.
    invoice_id = upload(client)
    require(db_path, invoice_id, 2)
    approve(client, invoice_id, token=KAVYA, user_id="sunil.joshi")
    result = approve(client, invoice_id, token=KAVYA, user_id="someone.else").json()
    assert result["approvals"] == 1
    assert sql(db_path, "SELECT user_id FROM approvals WHERE invoice_id = ?", invoice_id) == [("kavya.iyer",)]


def test_zero_required_still_needs_one_human_approval(client, db_path):
    invoice_id = upload(client)
    require(db_path, invoice_id, 0)
    assert client.get(f"/api/invoices/{invoice_id}", headers=auth(KAVYA)).json()["status"] != "approved"
    assert payments(db_path, invoice_id) == 0


# ---- 4.4 / 2 what can't be approved ------------------------------------------------------------------

def test_duplicate_cannot_be_approved(client, db_path):
    upload(client)
    duplicate_id = upload(client)  # same supplier and number: flagged duplicate by the code checks
    response = approve(client, duplicate_id)
    assert response.status_code == 409
    assert "duplicate" in response.json()["detail"].lower()
    assert payments(db_path, duplicate_id) == 0


def test_credit_note_cannot_be_approved_for_payment(client, db_path):
    invoice_id = upload(client)
    sql(db_path, "UPDATE invoices SET document_type = 'credit_note' WHERE id = ?", invoice_id)
    assert approve(client, invoice_id).status_code == 409
    assert payments(db_path, invoice_id) == 0


def test_approve_after_reject_is_refused(client, db_path):
    invoice_id = upload(client)
    assert reject(client, invoice_id).status_code == 200
    assert approve(client, invoice_id).status_code == 409
    assert payments(db_path, invoice_id) == 0


def test_reject_after_approve_is_refused(client, db_path):
    invoice_id = upload(client)
    approve(client, invoice_id)
    assert reject(client, invoice_id).status_code == 409
    status = client.get(f"/api/invoices/{invoice_id}", headers=auth(KAVYA)).json()["status"]
    assert status == "approved"


def test_repeated_reject_is_idempotent(client, db_path):
    invoice_id = upload(client)
    assert reject(client, invoice_id).status_code == 200
    assert reject(client, invoice_id).status_code == 200
    assert sql(db_path, "SELECT COUNT(*) FROM audit_log WHERE invoice_id = ? AND action = 'reject'",
               invoice_id) == [(1,)]


# ---- 4.5 a note when approving a reviewed document ---------------------------------------------------

def test_note_required_for_reviewed_document(client, db_path):
    invoice_id = upload(client, text=SUSPICIOUS)
    assert approve(client, invoice_id, note="   ").status_code == 422
    assert payments(db_path, invoice_id) == 0
    assert approve(client, invoice_id, note="Called vendor; markup is a template artefact").status_code == 200


def test_note_optional_for_ready_document(client, db_path):
    invoice_id = upload(client)
    assert approve(client, invoice_id, note="").status_code == 200


# ---- 4.7 audit log -----------------------------------------------------------------------------------

def test_approvals_and_rejections_are_audited(client, db_path):
    approved_id, rejected_id = upload(client), upload(client, name="b.txt", text=SUSPICIOUS)
    approve(client, approved_id, note="ok")
    reject(client, rejected_id, token=SUNIL, note="markup in remarks")
    rows = sql(db_path, "SELECT invoice_id, user_id, action, note, created_at FROM audit_log ORDER BY id")
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        (approved_id, "kavya.iyer", "approve", "ok"),
        (rejected_id, "sunil.joshi", "reject", "markup in remarks"),
    ]
    assert all(r[4] for r in rows)  # timestamped


def test_refused_attempts_are_not_recorded_as_decisions(client, db_path):
    invoice_id = upload(client)
    reject(client, invoice_id)
    approve(client, invoice_id)  # refused with 409
    assert sql(db_path, "SELECT action FROM audit_log WHERE invoice_id = ?", invoice_id) == [("reject",)]


# ---- identity and roles ------------------------------------------------------------------------------

@pytest.mark.parametrize("method, path", [
    ("get", "/api/invoices"), ("get", "/api/invoices/1"), ("get", "/api/stats"),
    ("post", "/api/invoices/1/approve"), ("post", "/api/invoices/1/reject"),
])
def test_requests_without_a_valid_token_are_refused(client, method, path):
    kwargs = {"json": {"note": "x"}} if method == "post" else {}
    assert getattr(client, method)(path, **kwargs).status_code == 401
    assert getattr(client, method)(path, headers=auth("not-a-token"), **kwargs).status_code == 401


def test_upload_without_a_token_is_refused(client):
    response = client.post("/api/invoices", files={"file": ("a.txt", DEV_001.encode(), "text/plain")})
    assert response.status_code == 401


def test_clerk_can_upload_but_not_decide(client, db_path):
    invoice_id = upload(client, token=CLERK)
    assert approve(client, invoice_id, token=CLERK).status_code == 403
    assert reject(client, invoice_id, token=CLERK).status_code == 403
    assert payments(db_path, invoice_id) == 0


def test_me_reports_the_authenticated_user(client):
    me = client.get("/api/me", headers=auth(KAVYA)).json()
    assert me == {"user_id": "kavya.iyer", "name": "Kavya Iyer", "role": "approver", "org_id": "meridian"}


# ---- tenancy: an org sees and acts on only its own documents -----------------------------------------

def test_other_org_cannot_read_or_decide(client, db_path):
    invoice_id = upload(client)
    assert client.get(f"/api/invoices/{invoice_id}", headers=auth(ACME)).status_code == 404
    assert approve(client, invoice_id, token=ACME).status_code == 404
    assert reject(client, invoice_id, token=ACME).status_code == 404
    assert client.get("/api/invoices", headers=auth(ACME)).json() == []
    assert payments(db_path, invoice_id) == 0


def test_org_comes_from_the_token_not_a_header(client):
    upload(client)
    spoofed = {**auth(ACME), "X-Org-Id": "meridian"}
    assert client.get("/api/invoices", headers=spoofed).json() == []


def test_stats_are_scoped_to_the_org(client):
    upload(client)
    assert client.get("/api/stats", headers=auth(KAVYA)).json()["invoices_processed"] == 1
    assert client.get("/api/stats", headers=auth(ACME)).json()["invoices_processed"] == 0
