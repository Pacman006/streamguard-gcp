"""Run a transient StreamGuard demo with a billing-disabled BigQuery project."""

import argparse
import hmac
import io
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from functools import partial
from pathlib import Path
from datetime import datetime, timezone

import google.auth
from google.api_core.exceptions import NotFound
from google.auth.transport.requests import AuthorizedSession
from google.cloud import bigquery

ROOT = Path(__file__).resolve().parents[1]
REGION = "us-central1"
DEMO_KEYS = {
    "partner-a": "streamguard-sandbox-synthetic-partner-a",
    "partner-b": "streamguard-sandbox-synthetic-partner-b",
}


def require(actual, expected, check):
    if actual != expected:
        raise RuntimeError(f"{check}: expected {expected!r}, got {actual!r}")


def check_billing(credentials, project):
    with AuthorizedSession(credentials) as session:
        response = session.get(
            f"https://cloudbilling.googleapis.com/v1/projects/{project}/billingInfo",
            timeout=15,
        )
        response.raise_for_status()
        require(response.json()["billingEnabled"], False, "Project billing")


def docker(command, *args, capture=False):
    result = subprocess.run(
        [*command, *args], cwd=ROOT, check=True, text=True, capture_output=capture
    )
    return result.stdout if capture else None


def wait_for(check, label, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(1)
    raise TimeoutError(f"Timed out waiting for {label}")


def healthy(base):
    try:
        with urllib.request.urlopen(f"{base}/healthz", timeout=3) as response:
            return json.load(response) == {"status": "ok"}
    except (OSError, ValueError):
        return False


def send(base, event_id, partner, cents, key):
    event = {
        "event_id": event_id,
        "partner_id": partner,
        "order_id": f"order-{event_id}",
        "amount_cents": cents,
        "currency": "USD",
        "event_timestamp": datetime.now(timezone.utc).isoformat(),
    }
    body = json.dumps(event).encode()
    signature = hmac.digest(key.encode(), body, "sha256").hex()
    request = urllib.request.Request(
        f"{base}/ingest",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Partner-ID": partner,
            "X-Signature-256": f"sha256={signature}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.load(response)["routed_to"]
    except urllib.error.HTTPError as response:
        return response.code, None


def quarantine(compose, event_id):
    names = compose("exec", "-T", "dlq-remediator", "ls", "/data/quarantine", capture=True)
    for name in names.splitlines():
        location = f"/data/quarantine/{name}"
        record = json.loads(compose("exec", "-T", "dlq-remediator", "cat", location, capture=True))
        payload = record.get("payload") or {}
        if payload.get("event_id") == event_id:
            require(payload["amount_cents"], "1999.00", "Quarantined cents")
            return location
    return None


def read_orders(compose):
    # An empty sink is normal until the asynchronous processor receives a push.
    output = compose(
        "exec", "-T", "stream-processor", "python", "-c",
        "from pathlib import Path; p = Path('/data/orders.jsonl'); "
        "print(p.read_text() if p.exists() else '')",
        capture=True,
    )
    return [json.loads(line) for line in output.splitlines() if line]


def sample_orders(compose, base, run):
    wait_for(lambda: healthy(base), "gateway health")
    baseline, replay = f"{run}-baseline", f"{run}-replay"
    require(send(base, baseline, "partner-a", 1200, DEMO_KEYS["partner-a"]), (200, "raw"), "Partner A")
    require(send(base, replay, "partner-b", "1999.00", DEMO_KEYS["partner-b"]), (202, "dlq"), "Partner B")
    require(send(base, f"{run}-bad-key", "partner-a", 1200, "bad-key"), (401, None), "Invalid signature")
    print("Local gateway verified: 200/raw, 202/DLQ and 401 for an invalid signature.")

    record = wait_for(lambda: quarantine(compose, replay), "quarantine object")
    compose("exec", "-T", "dlq-remediator", "python", "replay.py", record, "--dry-run")
    for _ in range(2):
        compose("exec", "-T", "dlq-remediator", "python", "replay.py", record)
    wait_for(lambda: len(read_orders(compose)) >= 2, "orders in local sink")
    time.sleep(2)
    rows = read_orders(compose)
    require(sorted(row["event_id"] for row in rows), sorted([baseline, replay]), "Persisted event IDs")
    print("Local replay verified: two publishes produced one corrected Partner B order.")
    return rows


def verify_bigquery(client, run, rows):
    dataset = bigquery.Dataset(f"{client.project}.streamguard_sandbox_{run}")
    dataset.default_table_expiration_ms = 3_600_000
    dataset.location = REGION
    dataset.labels = {"streamguard_demo": run}
    reference = dataset.reference
    try:
        client.create_dataset(dataset, timeout=20)
        print(f"Created temporary sandbox dataset {client.project}.{dataset.dataset_id}.")
        config = bigquery.LoadJobConfig(
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=bigquery.WriteDisposition.WRITE_EMPTY,
            schema=[
                bigquery.SchemaField(name, kind, mode="REQUIRED")
                for name, kind in (
                    ("event_id", "STRING"), ("partner_id", "STRING"), ("order_id", "STRING"),
                    ("amount_cents", "INTEGER"), ("currency", "STRING"), ("event_timestamp", "TIMESTAMP"),
                )
            ],
            time_partitioning=bigquery.TimePartitioning(field="event_timestamp"),
            clustering_fields=["partner_id"],
        )
        destination = reference.table("orders_realtime")
        with io.BytesIO("".join(json.dumps(row) + "\n" for row in rows).encode()) as source:
            job = client.load_table_from_file(source, destination, job_config=config)
        job.result(timeout=60)
        require(job.output_rows, 2, "BigQuery loaded rows")
        sql = f"""
            SELECT partner_id, COUNT(*) AS orders, SUM(amount_cents) AS total_cents
            FROM `{destination.project}.{destination.dataset_id}.{destination.table_id}`
            GROUP BY partner_id
            ORDER BY partner_id
        """
        query = bigquery.QueryJobConfig(maximum_bytes_billed=20 * 1024 * 1024)
        results = [dict(row) for row in client.query(sql, job_config=query).result(timeout=45)]
        require(
            results,
            [
                {"partner_id": "partner-a", "orders": 1, "total_cents": 1200},
                {"partner_id": "partner-b", "orders": 1, "total_cents": 1999},
            ],
            "BigQuery query results",
        )
        print(f"Live BigQuery Sandbox verified in {REGION}: {json.dumps(results)}")
    finally:
        remove_dataset(client, reference, run)


def remove_dataset(client, reference, run):
    try:
        dataset = client.get_dataset(reference, timeout=15)
    except NotFound:
        return
    require((dataset.labels or {}).get("streamguard_demo"), run, "Dataset ownership")
    client.delete_dataset(reference, delete_contents=True, not_found_ok=True, timeout=30)
    try:
        client.get_dataset(reference, timeout=15)
    except NotFound:
        print(f"Teardown verified: {reference.dataset_id} returned 404.")
        return
    raise RuntimeError(f"Temporary dataset still exists: {reference.dataset_id}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Google Cloud project ID with billing disabled")
    parser.add_argument("--port", type=int, default=18081, help="Unused local gateway port")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", args.project):
        parser.error("--project must be a Google Cloud project ID")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    check_billing(credentials, args.project)
    print(f"Verified billing is disabled for {args.project}.")
    os.environ["STREAMGUARD_PORT"] = str(args.port)
    run = uuid.uuid4().hex[:12]
    stack = f"streamguard-sandbox-{run}"
    with tempfile.TemporaryDirectory() as temporary:
        override = Path(temporary) / "sandbox-compose.json"
        override.write_text(json.dumps({"services": {"ingest-gateway": {"environment": {
            "LOCAL_HMAC_KEYS_JSON": json.dumps(DEMO_KEYS),
        }}}}), encoding="utf-8")
        compose = partial(docker, [
            "docker", "compose", "-p", stack, "-f", str(ROOT / "docker-compose.yml"),
            "-f", str(override),
        ])
        try:
            compose("up", "--build", "-d")
            rows = sample_orders(compose, f"http://127.0.0.1:{args.port}", run)
            with bigquery.Client(project=args.project, location=REGION, credentials=credentials) as client:
                verify_bigquery(client, run, rows)
        finally:
            compose("down", "--volumes", "--rmi", "local")
            require(compose("ps", "-aq", capture=True).strip(), "", "Remaining demo containers")
            for kind in ("network", "volume"):
                entries = docker(
                    ["docker", kind], "ls", "-q", "--filter", f"label=com.docker.compose.project={stack}",
                    capture=True,
                )
                require(entries.strip(), "", f"Remaining demo {kind}s")
            print("Teardown verified: no demo containers, networks or volumes remain.")


if __name__ == "__main__":
    main()
