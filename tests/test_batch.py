from uuid import UUID

import pytest
from pydantic import ValidationError

from app.payments.batch import PaymentBatch

PAYER = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
PAYEE = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
ENTRY = {"amount": "0.75", "payee_firm_uuid": PAYEE, "description": "Fee"}


def test_aggregation_preserves_original_payments():
    batch = PaymentBatch.model_validate({
        "payer_firm_uuid": PAYER,
        "payments": [ENTRY, ENTRY, {**ENTRY, "payee_firm_uuid": PAYEE.upper(), "amount": "1"}],
    })
    assert [payment.amount_cents for payment in batch.payments] == [75, 75, 100]
    changes = batch.balance_changes()
    assert changes == {UUID(PAYER): -250, UUID(PAYEE): 250}
    assert sum(changes.values()) == 0


@pytest.mark.parametrize(
    "payments",
    [
        [],
        [ENTRY] * 1001,
        [{**ENTRY, "payee_firm_uuid": PAYER.upper()}],
        [{**ENTRY, "payee_firm_uuid": "invalid"}],
        [{**ENTRY, "description": "bad\x00text"}],
        [{**ENTRY, "amount": 1.5}],
        [{"payee_firm_uuid": PAYEE, "amount": "1"}],
    ],
)
def test_rejects_bad_batches(payments):
    with pytest.raises(ValidationError):
        PaymentBatch.model_validate({"payer_firm_uuid": PAYER, "payments": payments})


def test_maximum_batch_size():
    batch = PaymentBatch.model_validate({"payer_firm_uuid": PAYER, "payments": [ENTRY] * 1000})
    assert batch.balance_changes()[UUID(PAYEE)] == 75_000
