import hashlib
import os
import re
import shutil
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from filelock import FileLock
from google.api_core.exceptions import Conflict
from google.cloud import bigquery

from shared.events import OrderEvent, atomic_write, json_bytes, strict_json, unpack_push

app = FastAPI(title="StreamGuard processor")
TABLE_ID = re.compile(r"[a-z][a-z0-9-]*\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+")
COLUMNS = {
    "event_id": "STRING",
    "partner_id": "STRING",
    "order_id": "STRING",
    "amount_cents": "INT64",
    "currency": "STRING",
    "event_timestamp": "TIMESTAMP",
}


def append_once(event):
    path = Path(os.getenv("LOCAL_ORDERS_PATH", "evidence/local/orders.jsonl"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(f"{path}.lock", timeout=10):
        if path.exists():
            with path.open("rb") as rows:
                if any(strict_json(row)["event_id"] == event.event_id for row in rows):
                    return

        def write(output):
            if path.exists():
                with path.open("rb") as rows:
                    shutil.copyfileobj(rows, output)
            output.write(json_bytes(event.dict()) + b"\n")

        atomic_write(path, write)


@lru_cache(maxsize=1)
def bigquery_client():
    return bigquery.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])


def merge_order(event):
    table = os.environ["BQ_TABLE"]
    if not TABLE_ID.fullmatch(table):
        raise ValueError("Invalid BQ_TABLE")
    client = bigquery_client()
    location = os.getenv("GCP_REGION", "us-central1")
    columns = ", ".join(COLUMNS)
    parameters = ", ".join(f"@{name}" for name in COLUMNS)
    sql = f"""MERGE `{table}` AS target
              USING (SELECT @event_id AS event_id) AS source
              ON target.event_id = source.event_id
              WHEN NOT MATCHED THEN
                INSERT ({columns}) VALUES ({parameters})"""
    values = event.dict()
    values["event_timestamp"] = datetime.fromisoformat(event.event_timestamp.replace("Z", "+00:00"))
    config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter(name, kind, values[name])
            for name, kind in COLUMNS.items()
        ],
        maximum_bytes_billed=int(os.getenv("BQ_MAX_BYTES", "104857600")),
    )
    identity = hashlib.sha256(json_bytes([table, event.event_id])).hexdigest()
    # All deliveries of an event share the same in-flight job. Advance only
    # past jobs confirmed to have failed, so ambiguous timeouts cannot fork it.
    for attempt in range(8):
        job_id = f"streamguard_{identity}_{attempt}"
        try:
            job = client.query(sql, job_config=config, job_id=job_id, location=location, timeout=5)
        except Conflict:
            job = client.get_job(job_id, location=location, timeout=5)
        if job.error_result:
            if job.error_result.get("reason") not in {
                "backendError", "internalError", "rateLimitExceeded", "jobRateLimitExceeded"
            }:
                raise RuntimeError("BigQuery rejected the event merge")
            continue
        job.result(timeout=25)
        return
    raise RuntimeError("BigQuery retry limit exceeded")


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.post("/process")
def process(envelope: dict):
    try:
        _, data, _ = unpack_push(envelope)
        payload = strict_json(data)
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        event = OrderEvent.parse_obj(payload)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid order message") from None
    if os.getenv("SINK_MODE") == "local":
        append_once(event)
    else:
        merge_order(event)
    return {"status": "processed"}
