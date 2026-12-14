from collections.abc import Iterable
from typing import NamedTuple
from uuid import UUID

from psycopg import Connection
from psycopg.rows import class_row

from .batch import PaymentBatch


class UnexpectedRowCount(RuntimeError):
    def __init__(self, operation: str, expected: int, actual: int):
        self.operation = operation
        self.expected = expected
        self.actual = actual
        super().__init__(f"{operation} affected {actual} rows, expected {expected}")


class Firm(NamedTuple):
    id: int
    uuid: UUID
    balance_cents: int


def lock_firms(connection: Connection, participants: Iterable[UUID]) -> dict[UUID, Firm]:
    with connection.cursor(row_factory=class_row(Firm)) as cursor:
        cursor.execute(
            """
            SELECT id, uuid::uuid, balance_cents
            FROM firms
            WHERE uuid = ANY(%s::text[])
            ORDER BY id
            FOR UPDATE
            """,
            ([str(participant) for participant in participants],),
        )
        return {firm.uuid: firm for firm in cursor}


def update_balances(connection: Connection, changes: dict[int, int]) -> None:
    result = connection.execute(
        """
        UPDATE firms AS firm
        SET balance_cents = firm.balance_cents + changes.delta
        FROM unnest(%s::integer[], %s::bigint[]) AS changes(id, delta)
        WHERE firm.id = changes.id
        """,
        (list(changes), list(changes.values())),
    )
    if result.rowcount != len(changes):
        raise UnexpectedRowCount("update_balances", len(changes), result.rowcount)


def insert_payments(connection: Connection, batch: PaymentBatch, firms: dict[UUID, Firm]) -> None:
    result = connection.execute(
        """
        INSERT INTO payments (payer_firm_id, payee_firm_id, amount_cents, description)
        SELECT %s::integer, payee_id, cents, description
        FROM unnest(%s::integer[], %s::integer[], %s::text[])
            AS entries(payee_id, cents, description)
        """,
        (
            firms[batch.payer_firm_uuid].id,
            [firms[payment.payee_firm_uuid].id for payment in batch.payments],
            [payment.amount_cents for payment in batch.payments],
            [payment.description for payment in batch.payments],
        ),
    )
    if result.rowcount != len(batch.payments):
        raise UnexpectedRowCount("insert_payments", len(batch.payments), result.rowcount)
