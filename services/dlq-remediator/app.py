import hashlib
import os
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from google.api_core.exceptions import PreconditionFailed
from google.cloud import storage

from shared.events import atomic_write, json_bytes, mask_pii, strict_json, unpack_push

app = FastAPI(title="StreamGuard quarantine")


@lru_cache(maxsize=1)
def storage_client():
    return storage.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])


def quarantine_record(message_id, data, attributes):
    try:
        decoded = strict_json(data)
        payload = mask_pii(decoded) if isinstance(decoded, dict) else None
    except (ValueError, RecursionError):
        payload = None
    forwarded = bool(attributes.get("CloudPubSubDeadLetterSourceSubscription"))
    if not forwarded and isinstance(payload, dict) and payload.get("kind") == "ingest_quarantine":
        return {"message_id": message_id, **payload}
    return {
        "message_id": message_id,
        "kind": "delivery_quarantine",
        "reason": "processor_delivery_failed" if forwarded else "unclassified_dlq",
        "payload_sha256": hashlib.sha256(data).hexdigest(),
        "payload": payload,
    }


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.post("/quarantine")
def quarantine(envelope: dict):
    try:
        message_id, data, attributes = unpack_push(envelope)
    except ValueError:
        raise HTTPException(400, "Invalid Pub/Sub envelope") from None
    digest = hashlib.sha256(message_id.encode()).hexdigest()
    name = f"{digest}.json"
    record = json_bytes(quarantine_record(message_id, data, attributes))
    if os.getenv("SINK_MODE") == "local":
        directory = Path(os.getenv("LOCAL_QUARANTINE_PATH", "evidence/quarantine"))
        atomic_write(directory / name, lambda output: output.write(record))
    else:
        bucket = storage_client().bucket(os.environ["QUARANTINE_BUCKET"])
        try:
            bucket.blob(name).upload_from_string(
                record, content_type="application/json", if_generation_match=0, timeout=20
            )
        except PreconditionFailed:
            pass  # A prior delivery created this message's object.
    return {"status": "quarantined", "object": name}
