import json

from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.main import create_app


def test_completion_events_exclude_request_data(client, db, example, events):
    path = "/v1/payments/bulk"
    example["payments"][0]["amount"] = "00000000006250.00"
    assert client.post(path, json=example).status_code == 201
    assert client.post(path + "?private=query-secret", json=example).status_code == 400
    assert client.get("/path-secret").status_code == 404
    assert client.get("/ready").status_code == 204
    records = events()
    assert [(e["method"], e["route"], e["status"]) for e in records] == [
        ("POST", path, 201), ("POST", path, 400), ("GET", "unmatched", 404), ("GET", "/ready", 204),
    ]
    assert all(e["duration_ms"] >= 0 for e in records)
    for value in (
        "query-secret", "path-secret", example["payer_firm_uuid"], *example["payments"][0].values(),
    ):
        assert value not in json.dumps(records)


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


def test_unhandled_error_still_logs_one_response(events):
    app = create_app()

    @app.get("/broken")
    def broken():
        raise RuntimeError("internal detail")

    response = TestClient(app, raise_server_exceptions=False).get("/broken")
    assert response.status_code == 500
    event, = events()
    assert event["status"] == 500
    assert "internal detail" not in json.dumps(event)
