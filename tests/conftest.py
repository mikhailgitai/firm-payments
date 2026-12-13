import os
from pathlib import Path

import psycopg
import pytest

from app.database import create_pool


@pytest.fixture(scope="session")
def database_url():
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture
def pool(database_url):
    with create_pool(database_url) as connections:
        connections.wait(timeout=5)
        yield connections


@pytest.fixture
def firms(db):
    return [row[0] for row in db.execute("SELECT uuid FROM firms ORDER BY id")]


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url, autocommit=True) as connection:
        assert connection.info.dbname == "payments_test"
        connection.execute("TRUNCATE payments, firms RESTART IDENTITY")
        connection.execute(Path("examples/seed.sql").read_text())
        yield connection
