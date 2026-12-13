from psycopg_pool import ConnectionPool

from . import repository
from .batch import PaymentBatch
from .money import MAX_CENTS


class PaymentRejected(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def process_batch(pool: ConnectionPool, batch: PaymentBatch) -> None:
    changes = batch.balance_changes()
    with pool.connection() as connection, connection.transaction():
        firms = repository.lock_firms(connection, changes)
        if firms.keys() != changes.keys():
            raise PaymentRejected("firm_not_found", "One or more firms do not exist.")

        updates = {}
        for participant, delta in changes.items():
            firm = firms[participant]
            balance = firm.balance_cents + delta
            if balance < 0:
                raise PaymentRejected("insufficient_funds", "Insufficient balance for this batch.")
            if balance > MAX_CENTS:
                raise PaymentRejected("balance_overflow", "A recipient balance would overflow.")
            updates[firm.id] = delta

        repository.update_balances(connection, updates)
        repository.insert_payments(connection, batch, firms)
