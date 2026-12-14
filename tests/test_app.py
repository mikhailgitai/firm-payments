import json
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from app.main import create_app


def assert_seed_unchanged(db):
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (5_000_000,), (50_000,), (200_000,),
    ]
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (0,)


def test_openapi(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema["info"]["title"] == "Firm payments"
    properties = schema["components"]["schemas"]["Payment"]["properties"]
    assert properties["amount"]["type"] == "string"
    assert properties["description"]["maxLength"] == 256
    for model in ("Payment", "PaymentBatch"):
        assert schema["components"]["schemas"][model]["additionalProperties"] is False


def test_swagger_examples_are_runnable(client, db, example):
    schema = client.get("/openapi.json").json()
    path = "/v1/payments/bulk"
    operation = schema["paths"][path]["post"]
    assert operation["tags"] == ["Payments"]
    assert operation["summary"] == "Process a bulk payment"
    assert "./verify.sh" in operation["description"]
    examples = operation["requestBody"]["content"]["application/json"]["examples"]
    assert next(iter(examples)) == "valid"
    assert examples["valid"]["value"] == example
    rejected = examples["insufficient_funds"]["value"]
    assert rejected == json.loads(Path("examples/insufficient-funds.json").read_text())

    response = client.post(path, json=rejected)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "insufficient_funds"
    assert_seed_unchanged(db)
    assert client.post(path, json=examples["valid"]["value"]).status_code == 201


def test_demo_amounts_match_seed_swagger_and_readme(client, db):
    operation = client.get("/openapi.json").json()["paths"]["/v1/payments/bulk"]["post"]
    examples = operation["requestBody"]["content"]["application/json"]["examples"]
    payer = examples["valid"]["value"]["payer_firm_uuid"]
    cents, = db.execute("SELECT balance_cents FROM firms WHERE uuid = %s", (payer,)).fetchone()
    opening = Decimal(cents) / 100

    totals = {}
    for name, example in examples.items():
        body = example["value"]
        assert body["payer_firm_uuid"] == payer
        totals[name] = sum(Decimal(item["amount"]) for item in body["payments"])
        assert f"${totals[name]:,.2f}" in example["summary"]

    assert totals["insufficient_funds"] == opening + Decimal("0.01")
    count, remaining = divmod(opening, totals["valid"])
    assert count == 3
    readme = Path("README.md").read_text(encoding="utf-8")
    assert f"${totals['insufficient_funds']:,.2f}" in readme
    for amount in (opening, totals["valid"], remaining):
        assert f"${amount:,.2f}" in operation["description"]
        assert f"${amount:,.2f}" in readme


def test_repeating_example_exhausts_demo_balance(client, db, example):
    path = "/v1/payments/bulk"
    for _ in range(3):
        assert client.post(path, json=example).status_code == 201
    response = client.post(path, json=example)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "insufficient_funds"
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (1_024_625,), (410_225,), (3_815_150,),
    ]
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (9,)


def test_openapi_error_responses(client):
    schema = client.get("/openapi.json").json()
    responses = schema["paths"]["/v1/payments/bulk"]["post"]["responses"]
    for status, model in [
        ("400", "BodyError"), ("413", "BodyError"), ("422", "InvalidBatch"),
        ("500", "ServiceError"), ("503", "ServiceError"),
    ]:
        body = responses[status]["content"]["application/json"]["schema"]
        assert body["$ref"] == f"#/components/schemas/{model}"
    assert "text/plain" in responses["413"]["content"]
    fallback = responses["500"]["content"]["text/plain"]
    assert fallback["schema"]["type"] == "string"
    assert fallback["example"] == "Internal Server Error"
    busy = responses["503"]["content"]
    assert busy["text/plain"]["schema"]["type"] == "string"
    assert busy["text/plain"]["example"] == "Service Unavailable"
    models = schema["components"]["schemas"]
    variants = models["InvalidBatch"]["properties"]["detail"]["anyOf"]
    assert {"$ref": "#/components/schemas/Rejection"} in variants
    assert {"type": "array", "items": {"$ref": "#/components/schemas/ValidationIssue"}} in variants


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
        ({"description": "x" * 257}, None),
        ({"payee_firm_uuid": "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"}, None),
        (None, None),
    ],
)
def test_rejected_request(client, db, example, change, code, events):
    if change:
        example["payments"][-1].update(change)
    else:
        example["payments"] = []
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 422
    event, = events()
    assert event["outcome"] == ("business_rejected" if code else "validation_error")
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert event["reason"] == code
    if code:
        assert response.json()["detail"]["code"] == code
        assert response.json()["detail"]["message"]
    assert_seed_unchanged(db)


@pytest.mark.parametrize("query", ["dry_run=true", "currency=EUR", "flag", "x=1&x=2"])
def test_query_parameters_rejected_before_debit(client, db, example, query):
    pool = client.app.state.pool
    before = pool.get_stats().get("requests_num", 0)
    response = client.post(f"/v1/payments/bulk?{query}", json=example)
    assert response.status_code == 400
    assert response.json() == {"detail": "This endpoint accepts no query parameters"}
    assert pool.get_stats().get("requests_num", 0) == before
    assert_seed_unchanged(db)


@pytest.mark.parametrize(
    "path, value",
    [
        (["dry_run"], True),
        (["payments", 0, "currency"], "EUR"),
        (["payments", 0, "amount_cents"], 1),
    ],
)
def test_unknown_fields_reject_entire_batch(client, db, example, path, value):
    target = example
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["type"] == "extra_forbidden"
    assert error["loc"] == ["body", *path]
    assert_seed_unchanged(db)


@pytest.mark.parametrize(
    "key, replacement",
    [
        ('"payments":', '"payments": [], "payments":'),
        ('"amount":', '"amount": "1.00", "amount":'),
        ('"amount":', r'"amount": "1.00", "\u0061mount":'),
    ],
)
def test_duplicate_json_keys_reject_entire_batch(client, db, example, key, replacement):
    body = json.dumps(example).replace(key, replacement, 1)
    response = client.post(
        "/v1/payments/bulk", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {"detail": "Duplicate JSON key"}
    assert_seed_unchanged(db)


def test_identical_payment_objects_remain_valid(client, db, example):
    example["payments"] = [example["payments"][0]] * 2
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 201
    assert db.execute("SELECT amount_cents FROM payments").fetchall() == [(625_000,), (625_000,)]
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (3_750_000,), (50_000,), (1_450_000,),
    ]


@pytest.mark.parametrize(
    "field, raw_value",
    [("amount", "1e400"), ("description", r'"\ud800"')],
)
def test_invalid_values_do_not_break_error_response(client, db, example, field, raw_value):
    example["payments"][0][field] = "PLACEHOLDER"
    body = json.dumps(example).replace('"PLACEHOLDER"', raw_value)
    response = client.post(
        "/v1/payments/bulk", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["loc"] == ["body", "payments", 0, field]
    assert set(error) == {"type", "loc", "msg"}
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (0,)


def test_unreadable_integer_rejected_before_validation(client, db, example):
    body = json.dumps(example).replace('"6250"', "9" * 4301)
    response = client.post(
        "/v1/payments/bulk", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str)
    assert_seed_unchanged(db)


def test_json_syntax_error_has_validation_details(client, db):
    response = client.post(
        "/v1/payments/bulk", content=b'{"payments":', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "json_invalid"
    assert_seed_unchanged(db)


def test_full_batch_at_body_limit(client, db, example):
    description = "🌐" * 256
    entry = {**example["payments"][0], "amount": "0.01", "description": description}
    example["payments"] = [entry] * 1000
    body = json.dumps(example, ensure_ascii=True).encode().ljust(4 * 1024 * 1024)
    response = client.post(
        "/v1/payments/bulk", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 201
    assert db.execute(
        "SELECT count(*) FROM payments WHERE description = %s", (description,)
    ).fetchone() == (1000,)
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (4_999_000,), (50_000,), (201_000,),
    ]


@pytest.mark.parametrize("streamed", [False, True])
def test_oversized_request_rejected_before_payment(client, db, example, streamed, events):
    body = json.dumps(example).encode().ljust(4 * 1024 * 1024)
    content = iter((body, b" ")) if streamed else body + b" "
    response = client.post(
        "/v1/payments/bulk", content=content, headers={"Content-Type": "application/json"}
    )
    assert ("content-length" in response.request.headers) is not streamed
    assert response.status_code == 413
    event, = events()
    assert (event["status"], event["route"]) == (413, "/v1/payments/bulk")
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert_seed_unchanged(db)


@pytest.mark.parametrize(
    "change, restore",
    [
        ("ALTER TABLE payments RENAME TO hidden_payments",
         "ALTER TABLE hidden_payments RENAME TO payments"),
        ("ALTER TABLE firms RENAME balance_cents TO hidden_balance",
         "ALTER TABLE firms RENAME hidden_balance TO balance_cents"),
        ("ALTER TABLE payments RENAME description TO hidden_description",
         "ALTER TABLE payments RENAME hidden_description TO description"),
    ],
)
def test_readiness_checks_schema_and_recovers(client, db, change, restore):
    assert client.get("/ready").status_code == 204
    db.execute(change)
    try:
        assert client.get("/openapi.json").status_code == 200
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.content == b""
    finally:
        db.execute(restore)
    assert client.get("/ready").status_code == 204
    assert_seed_unchanged(db)


def test_readiness_rejects_read_only_database(monkeypatch, database_url, db):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("PGOPTIONS", "-c default_transaction_read_only=on")
    with TestClient(create_app()) as client:
        with client.app.state.pool.connection() as connection:
            assert connection.execute("SHOW transaction_read_only").fetchone() == ("on",)
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.content == b""
    assert_seed_unchanged(db)


@pytest.fixture
def role_client(db, database_url, monkeypatch):
    name = "test_payments_" + uuid4().hex
    role = sql.Identifier(name)
    db.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(role))
    try:
        monkeypatch.setenv("DATABASE_URL", database_url)
        monkeypatch.setenv("PGOPTIONS", f"-c role={name}")
        with TestClient(create_app()) as client:
            with client.app.state.pool.connection() as connection:
                assert connection.execute("SELECT current_user").fetchone() == (name,)
            yield client, role
    finally:
        db.execute(sql.SQL("REVOKE ALL ON firms, payments FROM {}").format(role))
        db.execute(sql.SQL("DROP ROLE {}").format(role))


def test_readiness_rejects_reader_and_incomplete_grants(db, role_client):
    client, role = role_client
    db.execute(sql.SQL("GRANT SELECT ON firms, payments TO {}").format(role))
    assert client.get("/ready").status_code == 503
    db.execute(sql.SQL("GRANT UPDATE (balance_cents) ON firms TO {}").format(role))
    db.execute(sql.SQL(
        "GRANT INSERT (payer_firm_id, payee_firm_id, amount_cents) ON payments TO {}"
    ).format(role))
    assert client.get("/ready").status_code == 503
    db.execute(sql.SQL("GRANT INSERT (description) ON payments TO {}").format(role))
    assert client.get("/ready").status_code == 204
    assert_seed_unchanged(db)


def test_payment_writer_needs_no_history_access(db, role_client, example):
    client, role = role_client
    db.execute(sql.SQL("GRANT SELECT (id, uuid, balance_cents) ON firms TO {}").format(role))
    db.execute(sql.SQL(
        "GRANT INSERT (payer_firm_id, payee_firm_id, amount_cents, description) ON payments TO {}"
    ).format(role))
    assert client.get("/ready").status_code == 503
    db.execute(sql.SQL("GRANT UPDATE (balance_cents) ON firms TO {}").format(role))
    assert client.get("/ready").status_code == 204
    assert_seed_unchanged(db)
    assert client.post("/v1/payments/bulk", json=example).status_code == 201
    assert db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall() == [
        (3_674_875,), (170_075,), (1_405_050,),
    ]
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (3,)


def test_pool_timeout_and_recovery(client, db, example):
    pool = client.app.state.pool
    with ExitStack() as held:
        for _ in range(pool.max_size):
            held.enter_context(pool.connection())
        assert client.get("/ready").status_code == 503
        response = client.post("/v1/payments/bulk", json=example)
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["detail"]["code"] == "database_busy"
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (0,)
    assert client.get("/ready").status_code == 204
    assert client.post("/v1/payments/bulk", json=example).status_code == 201


def test_lock_timeout_and_recovery(client, db, example, events):
    with db.transaction():
        db.execute("SELECT id FROM firms WHERE id=2 FOR UPDATE")
        response = client.post("/v1/payments/bulk", json=example)
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "database_busy"
        event, = events()
        assert event["status"] == 503 and event["duration_ms"] >= 1900
        assert (event["outcome"], event["reason"]) == ("server_error", "database_busy")
        busy, = events("database_busy")
        assert busy["request_id"] == event["request_id"] == response.headers["X-Request-ID"]
        assert busy["reason"] == "LockNotAvailable"
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (0,)
    assert client.post("/v1/payments/bulk", json=example).status_code == 201


def test_incomplete_write_is_database_error(client, db, example, events, skipped_row):
    with skipped_row as operation:
        response = client.post("/v1/payments/bulk", json=example)
        assert response.status_code == 500
        assert response.headers["content-type"] == "application/json"
        assert response.json() == {"detail": {"code": "database_error"}}
        assert_seed_unchanged(db)
        event, = events()
        assert (event["status"], event["outcome"], event["reason"]) == (
            500, "server_error", "database_error",
        )
        failure, = events("database_error")
        assert failure["request_id"] == event["request_id"] == response.headers["X-Request-ID"]
        assert failure["reason"] == "unexpected_row_count"
        assert failure["operation"] == operation
        assert (failure["expected_rows"], failure["actual_rows"]) == (3, 2)
        assert not events("batch_committed")

    assert client.post("/v1/payments/bulk", json=example).status_code == 201
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (3,)


def test_confirmed_commit_rejection_is_database_error(client, db, example, events):
    # Fail at COMMIT with a known SQLSTATE while the connection is still healthy.
    db.execute("""
        CREATE FUNCTION test_reject_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'simulated serialization failure' USING ERRCODE = '40001';
        END $$;
        CREATE CONSTRAINT TRIGGER reject_at_commit AFTER INSERT ON payments
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION test_reject_commit()
    """)
    try:
        response = client.post("/v1/payments/bulk", json=example)
        assert response.status_code == 500
        assert response.json() == {"detail": {"code": "database_error"}}
        event, = events()
        assert event["reason"] == "database_error"
        failure, = events("database_error")
        assert failure["request_id"] == event["request_id"] == response.headers["X-Request-ID"]
        assert failure["sqlstate"] == "40001"
        assert_seed_unchanged(db)
    finally:
        db.execute("DROP FUNCTION test_reject_commit() CASCADE")

    assert client.post("/v1/payments/bulk", json=example).status_code == 201
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (3,)


def test_lost_commit_acknowledgement_does_not_repeat_batch(client, db, example, monkeypatch, events):
    transaction = psycopg.Connection.transaction

    @contextmanager
    def lose_acknowledgement(connection):
        with transaction(connection) as current:
            yield current
        raise psycopg.OperationalError("Simulated disconnect after commit")

    monkeypatch.setattr(psycopg.Connection, "transaction", lose_acknowledgement)
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "commit_outcome_unknown"
    event, = events()
    assert event["reason"] == "commit_outcome_unknown"
    unknown, = events("commit_outcome_unknown")
    assert unknown["request_id"] == event["request_id"] == response.headers["X-Request-ID"]
    assert unknown["payments"] == len(example["payments"])
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (3,)
    assert db.execute("SELECT balance_cents FROM firms WHERE id=1").fetchone() == (3_674_875,)
