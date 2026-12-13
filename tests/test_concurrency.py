import time
from concurrent.futures import ThreadPoolExecutor

import httpx2
import psycopg
import pytest


def send_payment(server, payer, payee, amount):
    return httpx2.post(
        f"http://{server}:8000/v1/payments/bulk",
        json={
            "payer_firm_uuid": payer,
            "payments": [{"payee_firm_uuid": payee, "amount": amount, "description": server}],
        },
        timeout=20,
        trust_env=False,
    )


def wait_for_lock_chain(observer, controller_pid, *, include_second):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        rows = observer.execute(
            """
            SELECT application_name, pid, pg_blocking_pids(pid)
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND application_name IN ('api-one', 'api-two')
              AND state = 'active' AND wait_event_type = 'Lock'
              AND query LIKE '%FOR UPDATE%'
            """
        ).fetchall()
        waiting = {name: (pid, blockers) for name, pid, blockers in rows}
        first = waiting.get("api-one")
        second = waiting.get("api-two")
        if first and controller_pid in first[1]:
            if not include_second or (second and first[0] in second[1]):
                return
        time.sleep(0.02)
    pytest.fail(f"Expected lock chain to PID {controller_pid}, saw {waiting}")


@pytest.mark.parametrize("opposite", [False, True], ids=["overspend", "opposite-transfers"])
def test_concurrent_transfers(database_url, db, firms, opposite):
    sender, recipient, other = firms
    db.execute("UPDATE firms SET balance_cents = CASE WHEN id = 3 THEN 0 ELSE 10000 END")
    first_amount = "30" if opposite else "80"
    second_payment = (recipient, sender, "20") if opposite else (sender, other, "80")

    with ThreadPoolExecutor(max_workers=2) as workers:
        with psycopg.connect(database_url) as controller:
            controller.execute("SELECT id FROM firms WHERE id=2 FOR UPDATE")
            first = workers.submit(send_payment, "api-one", sender, recipient, first_amount)
            wait_for_lock_chain(db, controller.info.backend_pid, include_second=False)
            second = workers.submit(send_payment, "api-two", *second_payment)
            wait_for_lock_chain(db, controller.info.backend_pid, include_second=True)

        first_response = first.result(timeout=10)
        second_response = second.result(timeout=10)

    assert first_response.status_code == 201, first_response.text
    balances = [row[0] for row in db.execute("SELECT balance_cents FROM firms ORDER BY id")]
    payments = db.execute(
        "SELECT payer_firm_id, payee_firm_id, amount_cents, description FROM payments ORDER BY id"
    ).fetchall()
    assert sum(balances) == 20_000
    if opposite:
        assert second_response.status_code == 201, second_response.text
        assert balances == [9_000, 11_000, 0]
        assert payments == [(1, 2, 3000, "api-one"), (2, 1, 2000, "api-two")]
    else:
        assert second_response.status_code == 422, second_response.text
        assert second_response.json()["detail"]["code"] == "insufficient_funds"
        assert balances == [2_000, 18_000, 0]
        assert payments == [(1, 2, 8000, "api-one")]
