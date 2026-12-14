import logging
from time import monotonic
from uuid import UUID

from psycopg import OperationalError
from psycopg_pool import ConnectionPool

from ..events import log_event
from . import repository
from .batch import PaymentBatch
from .money import MAX_CENTS


class CommitOutcomeUnknown(Exception):
    pass


class PaymentRejected(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def validate_changes(
    firms: dict[UUID, repository.Firm], changes: dict[UUID, int]
) -> dict[int, int]:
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
    return updates


def process_batch(pool: ConnectionPool, batch: PaymentBatch) -> None:
    changes = batch.balance_changes()
    started = monotonic()
    with pool.connection() as connection:
        acquired = monotonic()
        writes_complete = False
        try:
            with connection.transaction():
                firms = repository.lock_firms(connection, changes)
                locked = monotonic()
                updates = validate_changes(firms, changes)
                repository.update_balances(connection, updates)
                repository.insert_payments(connection, batch, firms)
                writes_complete = True
        except OperationalError as error:
            if writes_complete and (connection.broken or error.sqlstate is None):
                raise CommitOutcomeUnknown from error
            raise

    log_event(
        logging.INFO, "batch_committed",
        payments=len(batch.payments), firms=len(changes),
        pool_ms=round((acquired - started) * 1000, 3),
        lock_query_ms=round((locked - acquired) * 1000, 3),
        transaction_ms=round((monotonic() - acquired) * 1000, 3),
    )
