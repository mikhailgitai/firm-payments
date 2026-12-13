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


def run_contending_transfers(database_url, db, first_payment, second_payment):
    db.execute("UPDATE firms SET balance_cents = CASE WHEN id = 3 THEN 0 ELSE 10000 END")

    with ThreadPoolExecutor(max_workers=2) as workers:
        with psycopg.connect(database_url) as controller:
            controller.execute("SELECT id FROM firms WHERE id=2 FOR UPDATE")
            first = workers.submit(send_payment, "api-one", *first_payment)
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
    return second_response, balances, payments


def test_concurrent_overspend(database_url, db, firms):
    sender, recipient, other = firms
    response, balances, payments = run_contending_transfers(
        database_url, db, (sender, recipient, "80"), (sender, other, "80")
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "insufficient_funds"
    assert balances == [2_000, 18_000, 0]
    assert payments == [(1, 2, 8000, "api-one")]


@pytest.mark.parametrize(
    "payer_id, payee_id, expected_balances",
    [
        pytest.param(1, 2, [9_000, 11_000, 0], id="lower-id-pays-first"),
        pytest.param(2, 1, [11_000, 9_000, 0], id="higher-id-pays-first"),
    ],
)
def test_opposite_transfers(database_url, db, payer_id, payee_id, expected_balances):
    firms = dict(db.execute("SELECT id, uuid FROM firms"))
    payer, payee = firms[payer_id], firms[payee_id]
    response, balances, payments = run_contending_transfers(
        database_url, db, (payer, payee, "30"), (payee, payer, "20")
    )
    assert response.status_code == 201, response.text
    assert balances == expected_balances
    assert payments == [
        (payer_id, payee_id, 3000, "api-one"),
        (payee_id, payer_id, 2000, "api-two"),
    ]
