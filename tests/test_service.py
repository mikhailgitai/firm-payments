from uuid import uuid4

import pytest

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


def test_combined_credit_would_overflow(db, pool, firms):
    db.execute("UPDATE firms SET balance_cents = 2147483640 WHERE id=2")
    payer, recipient, _ = firms
    before = snapshot(db)
    batch = make_batch(payer, (recipient, "0.05", "one"), (recipient, "0.05", "two"))
    with pytest.raises(PaymentRejected) as caught:
        process_batch(pool, batch)
    assert caught.value.code == "balance_overflow"
    assert snapshot(db) == before
