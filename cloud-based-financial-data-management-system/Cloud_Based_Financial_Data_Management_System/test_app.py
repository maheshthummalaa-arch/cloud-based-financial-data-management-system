"""Quick tests: run with  python -m pytest -q   (or python test_app.py)"""
import os
import tempfile

import pytest

from app import create_app


@pytest.fixture()
def client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    app = create_app(path)
    yield app.test_client()
    os.remove(path)


def auth(client, username="alice", password="secret123"):
    client.post("/api/register", json={"username": username, "password": password})
    token = client.post("/api/login", json={"username": username,
                                            "password": password}).get_json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_health(client):
    assert client.get("/health").get_json() == {"status": "ok"}


def test_requires_auth(client):
    assert client.get("/api/accounts").status_code == 401


def test_full_flow(client):
    h = auth(client)
    acc = client.post("/api/accounts", json={"name": "Checking", "opening": 100},
                      headers=h).get_json()
    client.post("/api/transactions", headers=h, json={
        "account_id": acc["id"], "type": "income", "category": "Salary", "amount": 1000})
    tx = client.post("/api/transactions", headers=h, json={
        "account_id": acc["id"], "type": "expense", "category": "Food", "amount": 250.5}
    ).get_json()

    accounts = client.get("/api/accounts", headers=h).get_json()
    assert accounts[0]["balance"] == 849.5

    summary = client.get("/api/summary", headers=h).get_json()
    assert summary["total_income"] == 1000
    assert summary["total_expense"] == 250.5
    assert summary["net"] == 749.5

    assert client.put(f"/api/transactions/{tx['id']}", headers=h,
                      json={"amount": 50}).status_code == 200
    assert client.delete(f"/api/transactions/{tx['id']}", headers=h).status_code == 200
    assert client.get("/api/export.csv", headers=h).mimetype == "text/csv"


def test_validation(client):
    h = auth(client)
    acc = client.post("/api/accounts", json={"name": "Cash"}, headers=h).get_json()
    bad = client.post("/api/transactions", headers=h, json={
        "account_id": acc["id"], "type": "income", "category": "X", "amount": -5})
    assert bad.status_code == 400


def test_users_are_isolated(client):
    h1 = auth(client, "alice")
    h2 = auth(client, "bobby1")
    acc = client.post("/api/accounts", json={"name": "Mine"}, headers=h1).get_json()
    res = client.post("/api/transactions", headers=h2, json={
        "account_id": acc["id"], "type": "income", "category": "Hack", "amount": 10})
    assert res.status_code == 400
    assert client.get("/api/accounts", headers=h2).get_json() == []
