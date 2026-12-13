import json
import logging
import os
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.database import create_pool
from app.main import create_app


@pytest.fixture(scope="session")
def database_url():
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture
def client(monkeypatch, database_url):
    monkeypatch.setenv("DATABASE_URL", database_url)
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def example():
    return json.loads(Path("examples/request.json").read_text())


@pytest.fixture
def events(caplog):
    caplog.set_level(logging.INFO, logger="uvicorn.error")

    def find(name="request_completed"):
        messages = (r.getMessage() for r in caplog.records if r.name == "uvicorn.error")
        records = (json.loads(m) for m in messages if m.startswith("{"))
        return [record for record in records if record["event"] == name]

    return find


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
