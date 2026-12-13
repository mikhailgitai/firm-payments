import pytest

from app.database import create_pool


@pytest.mark.parametrize(
    "options, lock, statement",
    [
        (None, "2s", "5s"),
        ("", "2s", "5s"),
        ("-c timezone=Europe/Madrid", "2s", "5s"),
        ("-c lock_timeout=750", "750ms", "5s"),
        ("-c lock_timeout=0", "0", "5s"),
        ("-c statement_timeout=8000", "2s", "8s"),
        ("-c lock_timeout=15000 -c statement_timeout=30000", "15s", "30s"),
    ],
)
def test_pool_timeout_settings(database_url, monkeypatch, options, lock, statement):
    if options is None:
        monkeypatch.delenv("PGOPTIONS", raising=False)
    else:
        monkeypatch.setenv("PGOPTIONS", options)
    with create_pool(database_url) as pool, pool.connection() as connection:
        assert connection.execute("SHOW lock_timeout").fetchone() == (lock,)
        assert connection.execute("SHOW statement_timeout").fetchone() == (statement,)
        if options and "timezone" in options:
            assert connection.execute("SHOW timezone").fetchone() == ("Europe/Madrid",)
