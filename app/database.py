import os

from psycopg import Connection, IsolationLevel
from psycopg_pool import ConnectionPool


def configure_connection(connection: Connection) -> None:
    connection.isolation_level = IsolationLevel.READ_COMMITTED


def create_pool(database_url: str) -> ConnectionPool:
    return ConnectionPool(
        database_url,
        open=False,
        min_size=2,
        max_size=10,
        timeout=2,
        max_waiting=20,
        kwargs={"options": os.getenv("PGOPTIONS", "-c lock_timeout=2000 -c statement_timeout=5000")},
        configure=configure_connection,
    )


def payment_database_ready(pool: ConnectionPool) -> bool:
    # Stay within the two-second HTTP probe and leave the pool's normal timeouts intact.
    with pool.connection(timeout=0.5) as connection:
        connection.execute("SET LOCAL statement_timeout = '1s'")
        if connection.execute("SHOW transaction_read_only").fetchone() != ("off",):
            return False
        connection.execute(
            """
            SELECT f.id, f.uuid, f.balance_cents,
                   p.payer_firm_id, p.payee_firm_id, p.amount_cents, p.description
            FROM firms AS f CROSS JOIN payments AS p
            LIMIT 0
            """
        )
        return True
