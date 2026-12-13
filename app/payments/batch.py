from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field, model_validator

from .money import AMOUNT_PATTERN, MAX_AMOUNT_LENGTH, parse_cents

DollarString = Annotated[str, Field(pattern=AMOUNT_PATTERN, max_length=MAX_AMOUNT_LENGTH)]
AmountInCents = Annotated[int, BeforeValidator(parse_cents, json_schema_input_type=DollarString)]


class Payment(BaseModel, extra="forbid"):
    amount_cents: AmountInCents = Field(validation_alias="amount")
    payee_firm_uuid: UUID
    description: str = Field(max_length=256, pattern=r"^[^\x00]*$")


class PaymentBatch(BaseModel, extra="forbid"):
    payer_firm_uuid: UUID
    payments: list[Payment] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def reject_self_payments(self) -> Self:
        if any(payment.payee_firm_uuid == self.payer_firm_uuid for payment in self.payments):
            raise ValueError("A firm cannot pay itself")
        return self

    def balance_changes(self) -> dict[UUID, int]:
        credits: dict[UUID, int] = {}
        for payment in self.payments:
            payee = payment.payee_firm_uuid
            credits[payee] = credits.get(payee, 0) + payment.amount_cents
        return {self.payer_firm_uuid: -sum(credits.values()), **credits}
