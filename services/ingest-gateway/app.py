import hashlib
import hmac
import json
import os
import re
import threading
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from shared.events import OrderEvent, mask_pii, strict_json
from shared.publishing import publish

app = FastAPI(title="StreamGuard ingestion")
MAX_BODY_BYTES = 256 * 1024
PARTNER_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
SIGNATURE = re.compile(r"sha256=([a-fA-F0-9]{64})")


class PartnerKeys:
    def __init__(self):
        self.lock = threading.Lock()
        self.expires = 0
        self.keys = {}

    def get(self):
        with self.lock:
            if time.monotonic() >= self.expires:
                self.keys = self.load()
                self.expires = time.monotonic() + 300
            return self.keys

    @staticmethod
    def load():
        if os.getenv("SINK_MODE") == "local":
            payload = os.environ["LOCAL_HMAC_KEYS_JSON"]
        else:
            from google.cloud import secretmanager

            name = (
                f"projects/{os.environ['GOOGLE_CLOUD_PROJECT']}/secrets/"
                f"{os.getenv('HMAC_SECRET_ID', 'streamguard-partner-hmac-keys')}/versions/latest"
            )
            with secretmanager.SecretManagerServiceClient() as client:
                payload = client.access_secret_version(name=name, timeout=8).payload.data

        keys = strict_json(payload)
        if not isinstance(keys, dict) or not keys:
            raise ValueError("Expected a nonempty partner key object")
        validated = {}
        for partner, values in keys.items():
            if isinstance(values, str):
                values = [values]
            if (
                not PARTNER_ID.fullmatch(partner)
                or not isinstance(values, list)
                or not 1 <= len(values) <= 2
                or not all(isinstance(key, str) and len(key.encode()) >= 32 for key in values)
            ):
                raise ValueError("Invalid partner key configuration")
            validated[partner] = [key.encode() for key in values]
        return validated


partner_keys = PartnerKeys()


def log_event(severity, message, **fields):
    print(json.dumps({"severity": severity, "message": message, **fields}), flush=True)


def route(partner, supplied_digest, body):
    try:
        keys = partner_keys.get().get(partner, [])
    except Exception:
        log_event("ERROR", "partner_keys_unavailable")
        raise HTTPException(503, "Authentication temporarily unavailable") from None
    comparisons = [
        hmac.compare_digest(hmac.digest(key, body, "sha256"), supplied_digest)
        for key in keys
    ]
    if not any(comparisons):
        log_event("WARNING", "signature_rejected", partner_id=partner)
        raise HTTPException(401, "Invalid partner credentials")

    payload = None
    try:
        payload = strict_json(body)
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        event = OrderEvent.parse_obj(payload)
        if event.partner_id != partner:
            raise HTTPException(403, "Payload partner does not match signer")
    except (ValidationError, ValueError, RecursionError):
        reason = "schema_drift" if isinstance(payload, dict) else "malformed_json"
        # For malformed bodies preserve only a fingerprint. For JSON objects
        # retain sanitized data for remediation; reason codes contain no values.
        try:
            sanitized = mask_pii(payload) if isinstance(payload, dict) else None
        except RecursionError:
            sanitized = None
        record = {
            "kind": "ingest_quarantine",
            "partner_id": partner,
            "reason": reason,
            "payload_sha256": hashlib.sha256(body).hexdigest(),
            "payload": sanitized,
        }
        send(os.getenv("DLQ_TOPIC", "partner-events-dlq"), record, partner, "dlq")
        log_event("WARNING", reason, partner_id=partner)
        return JSONResponse(
            status_code=202,
            content={"status": "quarantined", "routed_to": "dlq", "error": reason},
        )

    send(os.getenv("RAW_TOPIC", "partner-events-raw"), event.dict(), partner, "raw")
    log_event("INFO", "event_accepted", partner_id=partner)
    return {"status": "accepted", "routed_to": "raw"}


def send(topic, payload, partner, destination):
    try:
        publish(topic, payload, partner_id=partner)
    except Exception:
        log_event("ERROR", "publish_failed", partner_id=partner, destination=destination)
        raise HTTPException(503, "Publish temporarily unavailable") from None


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.post("/ingest")
async def ingest(request: Request):
    partner = request.headers.get("X-Partner-ID", "")
    signature = SIGNATURE.fullmatch(request.headers.get("X-Signature-256", ""))
    if not PARTNER_ID.fullmatch(partner) or not signature:
        raise HTTPException(401, "Invalid partner credentials")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "Payload exceeds 256 KiB")
        body.extend(chunk)
    return await run_in_threadpool(route, partner, bytes.fromhex(signature.group(1)), bytes(body))
