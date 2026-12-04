import base64
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SERVICES = Path(__file__).resolve().parents[2] / "services"
PARTNER_KEYS = {
    "partner-a": "streamguard-demo-partner-a-2026-only",
    "partner-b": "streamguard-demo-partner-b-2026-only",
}

# The Docker build exposes the shared package at the import root.
import sys

sys.path.insert(0, str(SERVICES))


def service(name, file="app"):
    spec = importlib.util.spec_from_file_location(
        f"{name.replace('-', '_')}_{file}", SERVICES / name / f"{file}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def order(partner="partner-a", **changes):
    return {
        "event_id": "event-001",
        "partner_id": partner,
        "order_id": "order-001",
        "amount_cents": 1999,
        "currency": "USD",
        "event_timestamp": "2026-01-01T00:00:00Z",
        **changes,
    }


def push(payload, message_id="message-001", attributes=None):
    return {
        "message": {
            "messageId": message_id,
            "data": base64.b64encode(json.dumps(payload).encode()).decode(),
            "attributes": attributes or {},
        }
    }


@pytest.fixture
def gateway(monkeypatch):
    module = service("ingest-gateway")
    monkeypatch.setenv("SINK_MODE", "local")
    monkeypatch.setenv("LOCAL_HMAC_KEYS_JSON", json.dumps(PARTNER_KEYS))
    sent = []
    monkeypatch.setattr(module, "publish", lambda topic, payload, **attrs: sent.append((topic, payload, attrs)))
    with TestClient(module.app) as client:
        def send(payload, partner="partner-a", key=None):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            signature = hmac.new((key or PARTNER_KEYS[partner]).encode(), body, hashlib.sha256).hexdigest()
            return client.post(
                "/ingest",
                content=body,
                headers={"X-Partner-ID": partner, "X-Signature-256": f"sha256={signature}"},
            )

        yield send, sent
