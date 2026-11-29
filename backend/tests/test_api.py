import pytest
from fastapi.testclient import TestClient

from ledgerline.api import app
from ledgerline.config import REPO_ROOT

AUTH = {"Authorization": "Bearer dev-kavya"}  # from backend/users.dev.json


@pytest.fixture
def client(tmp_path, monkeypatch, fake_llm):
    monkeypatch.setenv("LEDGERLINE_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("LEDGERLINE_USERS_FILE", str(REPO_ROOT / "backend" / "users.dev.json"))
    return TestClient(app)


def test_upload_list_get_approve(client):
    uploaded = client.post("/api/invoices", headers=AUTH,
                           files={"file": ("dev_001.txt", b"some invoice text", "text/plain")})
    assert uploaded.status_code == 200
    invoice_id = uploaded.json()["id"]

    listed = client.get("/api/invoices", headers=AUTH).json()
    assert [row["id"] for row in listed] == [invoice_id]

    detail = client.get(f"/api/invoices/{invoice_id}", headers=AUTH).json()
    assert detail["invoice_number"] == "SIS/26-27/0042"

    approved = client.post(f"/api/invoices/{invoice_id}/approve", headers=AUTH, json={"note": "ok"})
    assert approved.json()["status"] == "approved"


def test_stats_counts_processed_documents(client):
    client.post("/api/invoices", headers=AUTH, files={"file": ("a.txt", b"text", "text/plain")})
    assert client.get("/api/stats", headers=AUTH).json()["invoices_processed"] == 1


def test_health_needs_no_token(client):
    assert client.get("/api/health").json() == {"ok": True}
