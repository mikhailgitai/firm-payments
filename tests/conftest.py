import os
from pathlib import Path

import psycopg
import pytest


@pytest.fixture(scope="session")
def database_url():
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url, autocommit=True) as connection:
        assert connection.info.dbname == "payments_test"
        connection.execute("TRUNCATE payments, firms RESTART IDENTITY")
        connection.execute(Path("examples/seed.sql").read_text())
        yield connection
