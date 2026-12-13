import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import psycopg
import pytest

from app.payments.repository import lock_firms


def test_locks_lower_id_first_even_if_heap_is_reversed(db, database_url, firms):
    # Move firm 1 after firm 2 in the heap without changing either balance.
    db.execute("UPDATE firms SET name = name WHERE id = 1")
    assert db.execute("SELECT id FROM firms WHERE id IN (1, 2) ORDER BY ctid").fetchall() == [
        (2,), (1,),
    ]
    with psycopg.connect(database_url) as worker, ThreadPoolExecutor(max_workers=1) as tasks:
        # Force a sequential scan to make the physical order relevant without ORDER BY.
        worker.execute("SET LOCAL enable_indexscan = off")
        worker.execute("SET LOCAL enable_bitmapscan = off")
        worker.execute("SET LOCAL enable_indexonlyscan = off")
        worker.execute("SET LOCAL lock_timeout = '10s'")
        worker_pid = worker.info.backend_pid
        with psycopg.connect(database_url) as gate:
            gate.execute("SELECT id FROM firms WHERE id=2 FOR UPDATE")
            participants = [UUID(firms[1]), UUID(firms[0])]
            future = tasks.submit(lock_firms, worker, participants)
            deadline = time.monotonic() + 5
            while not db.execute(
                "SELECT %s = ANY(pg_blocking_pids(%s))", (gate.info.backend_pid, worker_pid)
            ).fetchone()[0]:
                if future.done():
                    pytest.fail(f"worker finished before reaching the gate: {future.result()}")
                if time.monotonic() >= deadline:
                    pytest.fail("worker did not wait for firm 2")
                time.sleep(0.01)

            # The worker is blocked on firm 2. Firm 1 should already be locked by it.
            unlocked = db.execute("SELECT id FROM firms WHERE id=1 FOR UPDATE SKIP LOCKED").fetchone()
            assert unlocked is None, "firm 1 was still free when the worker waited on firm 2"
        assert set(future.result(timeout=5)) == set(participants)
