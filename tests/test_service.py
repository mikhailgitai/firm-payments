from uuid import uuid4

import psycopg
import pytest

from app.payments import repository
from app.payments.batch import PaymentBatch
from app.payments.service import PaymentRejected, process_batch


def make_batch(payer, *payments):
    return PaymentBatch.model_validate({
        "payer_firm_uuid": payer,
        "payments": [
            {"payee_firm_uuid": payee, "amount": amount, "description": description}
            for payee, amount, description in payments
        ],
    })


def snapshot(db):
    balances = db.execute("SELECT balance_cents FROM firms ORDER BY id").fetchall()
    payments = db.execute(
        "SELECT payer_firm_id, payee_firm_id, amount_cents, description FROM payments ORDER BY id"
    ).fetchall()
    return [row[0] for row in balances], payments


def test_spend_entire_balance_and_keep_each_entry(db, pool, firms):
    payer, first, second = firms
    batch = make_batch(payer, (first, "1.25", "fee"), (second, "49997.5", "other"),
                       (first, "1.25", "fee"))
    process_batch(pool, batch)
    balances, payments = snapshot(db)
    assert balances == [0, 50_250, 5_199_750]
    assert sum(balances) == 5_250_000
    assert payments == [(1, 2, 125, "fee"), (1, 3, 4_999_750, "other"), (1, 2, 125, "fee")]


@pytest.mark.parametrize("missing", ["payer", "recipient"])
def test_unknown_firm_rejects_even_valid_entries(db, pool, firms, missing):
    payer, first, second = firms
    if missing == "payer":
        payer = uuid4()
    else:
        second = uuid4()
    before = snapshot(db)
    with pytest.raises(PaymentRejected) as caught:
        process_batch(pool, make_batch(payer, (first, "1", "one"), (second, "1", "two")))
    assert caught.value.code == "firm_not_found"
    assert snapshot(db) == before


def test_insufficient_for_whole_batch(db, pool, firms):
    payer, first, second = firms
    before = snapshot(db)
    with pytest.raises(PaymentRejected) as caught:
        process_batch(pool, make_batch(payer, (first, "50000", "one"), (second, "0.01", "two")))
    assert caught.value.code == "insufficient_funds"
    assert snapshot(db) == before


def test_last_available_cent_is_accepted_and_next_one_rejected(db, pool, firms):
    payer, recipient, _ = firms
    db.execute("UPDATE firms SET balance_cents = 2147483646 WHERE id = 2")
    batch = make_batch(payer, (recipient, "0.01", "limit"))
    process_batch(pool, batch)
    at_limit = snapshot(db)
    assert at_limit == ([4_999_999, 2_147_483_647, 200_000], [(1, 2, 1, "limit")])

    with pytest.raises(PaymentRejected) as caught:
        process_batch(pool, batch)
    assert caught.value.code == "balance_overflow"
    assert snapshot(db) == at_limit


def test_combined_credit_would_overflow(db, pool, firms):
    db.execute("UPDATE firms SET balance_cents = 2147483640 WHERE id=2")
    payer, recipient, _ = firms
    before = snapshot(db)
    batch = make_batch(payer, (recipient, "0.05", "one"), (recipient, "0.05", "two"))
    with pytest.raises(PaymentRejected) as caught:
        process_batch(pool, batch)
    assert caught.value.code == "balance_overflow"
    assert snapshot(db) == before


@pytest.mark.parametrize(
    "trigger, message",
    [
        ("BEFORE UPDATE ON firms FOR EACH ROW WHEN (OLD.id = 2)", "updated balances"),
        ("BEFORE INSERT ON payments FOR EACH ROW WHEN (NEW.payee_firm_id = 3)", "recorded payments"),
    ],
    ids=["short-update", "short-insert"],
)
def test_incomplete_write_rolls_back_whole_batch(db, pool, firms, trigger, message):
    payer, first, second = firms
    batch = make_batch(payer, (first, "2", "one"), (second, "1", "two"))
    before = snapshot(db)
    # PostgreSQL skips one row without raising a SQL error.
    db.execute(f"""
        CREATE FUNCTION test_skip_row() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RETURN NULL;
        END $$;
        CREATE TRIGGER skip_one {trigger} EXECUTE FUNCTION test_skip_row()
    """)
    try:
        with pytest.raises(RuntimeError, match=f"Unexpected number of {message}"):
            process_batch(pool, batch)
        assert snapshot(db) == before
    finally:
        db.execute("DROP FUNCTION test_skip_row() CASCADE")

    process_batch(pool, batch)
    assert snapshot(db) == (
        [4_999_700, 50_200, 200_100],
        [(1, 2, 200, "one"), (1, 3, 100, "two")],
    )


def test_insert_failure_rolls_back_balance_updates(db, pool, firms, monkeypatch):
    payer, first, second = firms
    before = snapshot(db)
    batch = make_batch(payer, (first, "2", "normal"), (second, "1", "reject in DB"))
    insert = repository.insert_payments
    observed = []

    def observe_before_insert(connection, request, locked_firms):
        observed.append(snapshot(connection))
        insert(connection, request, locked_firms)

    db.execute(
        "ALTER TABLE payments ADD CONSTRAINT test_reject_description "
        "CHECK (description <> 'reject in DB')"
    )
    try:
        with monkeypatch.context() as patch:
            patch.setattr(repository, "insert_payments", observe_before_insert)
            with pytest.raises(psycopg.errors.CheckViolation) as failure:
                process_batch(pool, batch)
        assert failure.value.sqlstate == "23514"
        assert failure.value.diag.constraint_name == "test_reject_description"
        assert observed == [([4_999_700, 50_200, 200_100], [])]
        assert snapshot(db) == before
    finally:
        db.execute("ALTER TABLE payments DROP CONSTRAINT test_reject_description")

    process_batch(pool, make_batch(payer, (second, "1", "retry with valid input")))
    assert snapshot(db) == ([4_999_900, 50_000, 200_100], [(1, 3, 100, "retry with valid input")])
