import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(monkeypatch, database_url):
    monkeypatch.setenv("DATABASE_URL", database_url)
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def example():
    return json.loads(Path("examples/request.json").read_text())


def test_openapi(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "Firm payments"
    properties = schema["components"]["schemas"]["Payment"]["properties"]
    assert properties["amount"]["type"] == "string"


def test_original_request(client, db, example):
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 201
    assert response.content == b""
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (3_674_875,), (170_075,), (1_405_050,),
    ]
    assert db.execute(
        "SELECT payer_firm_id, payee_firm_id, amount_cents, description FROM payments ORDER BY id"
    ).fetchall() == [
        (1, 3, 625_000, "Overflow returns, August 2026"),
        (1, 3, 580_050, "Amended returns, August 2026"),
        (1, 2, 120_075, "Bookkeeping cleanup, 3 clients"),
    ]


@pytest.mark.parametrize(
    "change, code",
    [
        ({"amount": "50000"}, "insufficient_funds"),
        ({"payee_firm_uuid": str(uuid4())}, "firm_not_found"),
        ({"amount": "1.555"}, None),
        ({"amount": 1.5}, None),
        ({"payee_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"}, None),
        (None, None),
    ],
)
def test_rejected_request(client, db, example, change, code):
    if change:
        example["payments"][-1].update(change)
    else:
        example["payments"] = []
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 422
    if code:
        assert response.json()["detail"]["code"] == code
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (5_000_000,), (50_000,), (200_000,),
    ]
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (0,)
