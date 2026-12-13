import os

from psycopg import Connection, IsolationLevel
from psycopg_pool import ConnectionPool


def configure_connection(connection: Connection) -> None:
    connection.isolation_level = IsolationLevel.READ_COMMITTED


def create_pool(database_url: str) -> ConnectionPool:
    # PostgreSQL applies -c settings in order. Let PGOPTIONS override either default.
    options = "-c lock_timeout=2000 -c statement_timeout=5000"
    if extra_options := os.getenv("PGOPTIONS"):
        options += f" {extra_options}"

    return ConnectionPool(
        database_url,
        open=False,
        min_size=2,
        max_size=10,
        timeout=2,
        max_waiting=20,
        kwargs={"options": options},
        configure=configure_connection,
    )


def payment_database_ready(pool: ConnectionPool) -> bool:
    # Stay within the two-second HTTP probe and leave the pool's normal timeouts intact.
    with pool.connection(timeout=0.5) as connection:
        connection.execute("SET LOCAL statement_timeout = '1s'")
        row = connection.execute(
            """
            SELECT current_setting('transaction_read_only') = 'off'
               AND has_column_privilege('firms', 'id', 'SELECT')
               AND has_column_privilege('firms', 'uuid', 'SELECT')
               AND has_column_privilege('firms', 'balance_cents', 'SELECT')
               AND has_column_privilege('firms', 'balance_cents', 'UPDATE')
               AND has_column_privilege('payments', 'payer_firm_id', 'INSERT')
               AND has_column_privilege('payments', 'payee_firm_id', 'INSERT')
               AND has_column_privilege('payments', 'amount_cents', 'INSERT')
               AND has_column_privilege('payments', 'description', 'INSERT')
            """
        ).fetchone()
        return row == (True,)
