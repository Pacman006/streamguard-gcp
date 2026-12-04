import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from conftest import order, push, service


def test_valid_ingestion_publishes_raw(gateway):
    send, sent = gateway
    event = order()
    response = send(event)
    assert response.status_code == 200
    assert response.json() == {"status": "accepted", "routed_to": "raw"}
    assert sent == [("partner-events-raw", event, {"partner_id": "partner-a"})]


def test_drift_routes_to_dlq_and_replay_recovers(gateway):
    send, sent = gateway
    event = order("partner-b", amount_cents="1999.00")
    response = send(event, "partner-b")
    assert response.status_code == 202
    assert response.json() == {
        "status": "quarantined", "routed_to": "dlq", "error": "schema_drift"
    }
    topic, quarantine, _ = sent[0]
    assert topic == "partner-events-dlq"
    assert quarantine["payload"] == event
    replay = service("dlq-remediator", "replay")
    assert replay.prepare(quarantine).dict() == order("partner-b")
    quarantine["payload"]["amount_cents"] = "1999.01"
    with pytest.raises(ValueError):
        replay.prepare(quarantine)


def test_bad_signature_and_cross_partner_payload_are_rejected(gateway):
    send, sent = gateway
    assert send(order(), key="wrong").status_code == 401
    assert send(order("partner-b")).status_code == 403
    assert sent == []


def test_malformed_payload_stores_fingerprint_without_body(gateway):
    send, sent = gateway
    response = send(b'{"phone":"+15550000000"')
    assert response.status_code == 202
    assert response.json()["error"] == "malformed_json"
    assert sent[0][1]["payload"] is None
    assert len(sent[0][1]["payload_sha256"]) == 64


def test_dlq_masks_nested_pii_and_deduplicates_object(monkeypatch, tmp_path):
    monkeypatch.setenv("SINK_MODE", "local")
    monkeypatch.setenv("LOCAL_QUARANTINE_PATH", str(tmp_path))
    module = service("dlq-remediator")
    payload = {"customer_email": "a@example.test", "nested": [{"Phone": "555"}]}
    with TestClient(module.app) as client:
        first = client.post("/quarantine", json=push(payload))
        second = client.post("/quarantine", json=push(payload))
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_bytes())["payload"] == {
        "customer_email": "[REDACTED]", "nested": [{"Phone": "[REDACTED]"}]
    }


def test_processor_deduplicates_concurrent_deliveries(monkeypatch, tmp_path):
    destination = tmp_path / "orders.jsonl"
    monkeypatch.setenv("SINK_MODE", "local")
    monkeypatch.setenv("LOCAL_ORDERS_PATH", str(destination))
    module = service("stream-processor")
    event = order()
    with TestClient(module.app) as client, ThreadPoolExecutor(max_workers=4) as pool:
        def deliver(index):
            return client.post("/process", json=push(event, f"message-{index}")).status_code

        assert list(pool.map(deliver, range(4))) == [200] * 4
    assert [json.loads(row) for row in destination.read_bytes().splitlines()] == [event]
