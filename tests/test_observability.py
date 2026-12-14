import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID

import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.main import create_app
from app.payments import router


def test_completion_events_exclude_request_data(client, db, example, events):
    path = "/v1/payments/bulk"
    example["payments"][0]["amount"] = "00000000006250.00"
    assert client.post(path, json=example).status_code == 201
    assert client.post(path + "?private=query-secret", json=example).status_code == 400
    assert client.get("/path-secret").status_code == 404
    assert client.get("/ready").status_code == 204
    assert client.get("/ready/", follow_redirects=False).status_code == 307
    records = events()
    assert [(e["method"], e["route"], e["status"]) for e in records] == [
        ("POST", path, 201), ("POST", path, 400), ("GET", "unmatched", 404), ("GET", "/ready", 204),
        ("GET", "unmatched", 307),
    ]
    assert [e["outcome"] for e in records] == [
        "success", "client_error", "client_error", "success", "redirect",
    ]
    assert all(e["duration_ms"] >= 0 for e in records)
    for value in (
        "query-secret", "path-secret", example["payer_firm_uuid"], *example["payments"][0].values(),
    ):
        assert value not in json.dumps(records + events("batch_committed"))


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"])
def test_documentation_routes_exclude_query_and_unknown_paths(path, events):
    client = TestClient(create_app())
    assert client.get(path + "?private=query-secret").status_code == 200
    assert client.get(path + "/path-secret").status_code == 404
    success, missing = events()
    assert (success["route"], success["outcome"]) == (path, "success")
    assert (missing["route"], missing["outcome"]) == ("unmatched", "client_error")
    assert "secret" not in json.dumps(events())


def test_concurrent_requests_correlate_responses_and_worker_logs(
    client, db, example, events, monkeypatch,
):
    rendezvous = Barrier(2, timeout=5)
    process = router.process_batch

    def overlap(pool, batch):
        rendezvous.wait()
        process(pool, batch)

    def submit(size):
        response = client.post(
            "/v1/payments/bulk",
            json={**example, "payments": example["payments"][:size]},
            headers={"X-Request-ID": "caller-supplied"},
        )
        assert response.status_code == 201
        return response.headers["X-Request-ID"]

    monkeypatch.setattr(router, "process_batch", overlap)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = workers.map(submit, [1, 3])
    assert first != second
    assert all(UUID(value).version == 4 for value in (first, second))
    assert sorted(e["request_id"] for e in events()) == sorted([first, second])
    commits = events("batch_committed")
    assert len(commits) == 2
    assert {e["request_id"]: e["payments"] for e in commits} == {first: 1, second: 3}
    for event in commits:
        assert event["pool_ms"] >= 0
        assert event["transaction_ms"] >= event["lock_query_ms"] >= 0


def test_balance_overflow_logs_only_the_business_code(client, db, example, events):
    db.execute("UPDATE firms SET balance_cents = 2147483647 WHERE id = 2")
    response = client.post("/v1/payments/bulk", json=example)
    assert response.status_code == 422
    event, = events()
    assert (event["outcome"], event["reason"]) == ("business_rejected", "balance_overflow")
    assert response.json()["detail"]["message"] not in json.dumps(event)


def test_duration_includes_final_stream_chunk(monkeypatch, events):
    now = 1.0
    monkeypatch.setattr("app.main.monotonic", lambda: now)
    app = create_app()

    @app.get("/stream")
    async def stream():
        async def chunks():
            nonlocal now
            yield b"first"
            now += 0.125
            yield b"last"

        return StreamingResponse(chunks())

    assert TestClient(app).get("/stream").content == b"firstlast"
    event, = events()
    assert event["duration_ms"] == 125


def test_unhandled_error_still_logs_one_response(database_url, example, events, monkeypatch):
    def broken(pool, batch):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(router, "process_batch", broken)
    monkeypatch.setenv("DATABASE_URL", database_url)
    with TestClient(create_app(), raise_server_exceptions=False) as http:
        response = http.post("/v1/payments/bulk", json=example)
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "Internal Server Error"
    assert not events("database_error")
    event, = events()
    assert event["status"] == 500
    assert event["reason"] is None
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert "internal detail" not in json.dumps(event)
