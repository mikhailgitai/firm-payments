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
