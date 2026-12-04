# RB-001 | Partner B schema drift

**Trigger** A signed Partner B order is returning HTTP 202 with `routed_to=dlq`. The common case is a string in `amount_cents`, which expects a signed 64-bit JSON integer.

## Reproduce and isolate

From the repository root with Docker and k6 running, start the emulator and wait for the gateway health check to pass.

```bash
set -e
make local-up
curl --fail --retry 10 --retry-delay 1 --retry-all-errors "http://127.0.0.1:${STREAMGUARD_PORT:-8080}/healthz"
make baseline-load
make inject-schema-drift
```

Both k6 thresholds should pass. During drift, Partner A expects 200/raw every time, and Partner B expects 202/dlq every time. Examine the gateway’s structured logs and copy a quarantine record. Allow time for asynchronous delivery if no record is present yet.

```bash
docker compose logs --tail=40 ingest-gateway
mkdir -p evidence/local
record="$(docker compose exec -T dlq-remediator ls -t /data/quarantine | head -n 1)"
test -n "$record"
docker compose cp "dlq-remediator:/data/quarantine/$record" evidence/local/order.json
python -m json.tool evidence/local/order.json
```

## Validate and replay a correction

Confirm the record has `kind=ingest_quarantine`, `partner_id=partner-b` and `reason=schema_drift`. Confirm the partner intended integer cents. For this incident, the replay command converts the decimal string `"1999.00"` to exactly 1999 cents. If manual changes are needed, edit the copy while preserving the original event ID and partner. The dry run must succeed before publishing.

```bash
docker compose cp evidence/local/order.json dlq-remediator:/tmp/streamguard-replay.json
make replay RECORD=/tmp/streamguard-replay.json REPLAY_FLAGS=--dry-run
make replay RECORD=/tmp/streamguard-replay.json
```

Repeat the following check after Pub/Sub delivers the replay. A single matching row confirms the fix. Replaying again should leave the count at one.

```bash
docker compose cp stream-processor:/data/orders.jsonl evidence/local/orders.jsonl
python - <<'PYTHON'
import json
from pathlib import Path

root = Path("evidence/local")
event_id = json.loads((root / "order.json").read_bytes())["payload"]["event_id"]
rows = [json.loads(row) for row in (root / "orders.jsonl").read_bytes().splitlines()]
matching = [row for row in rows if row["event_id"] == event_id]
assert len(matching) == 1 and matching[0]["amount_cents"] == 1999, matching
print("Verified one corrected order")
PYTHON
```

If the record contains only a fingerprint, ask the partner to resend corrected JSON using its original event ID. If validation rejects the intended amount, confirm the contract with the partner before editing and replaying. Close the incident after the partner sends a valid integer payload and 202s subside.

## Live cloud procedure

Use an authorized operator with object read access and `roles/pubsub.publisher` on `partner-events-raw`. The remediator runtime retains object-create permissions only. With application default credentials and an active virtual environment, run from the repository root.

```bash
set -e
export GOOGLE_CLOUD_PROJECT="$(gcloud config get-value project)"
bucket="$(terraform -chdir=terraform/envs/dev output -raw quarantine_bucket)"
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="ingest-gateway" AND jsonPayload.partner_id="partner-b" AND jsonPayload.message="schema_drift"' --freshness=1h --limit=20
gcloud storage ls --long "gs://$bucket/"
: "${OBJECT_NAME:?Set OBJECT_NAME to the reviewed quarantine object's filename}"
umask 077
record_file="$(mktemp)"
trap 'rm -f "$record_file"' EXIT
gcloud storage cp "gs://$bucket/$OBJECT_NAME" "$record_file"
export PYTHONPATH="$PWD/services"
python services/dlq-remediator/replay.py "$record_file" --dry-run
python services/dlq-remediator/replay.py "$record_file"
event_id="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["payload"]["event_id"])' "$record_file")"
bq --project_id="$GOOGLE_CLOUD_PROJECT" --location=us-central1 query --use_legacy_sql=false \
  --parameter="id:STRING:$event_id" \
  'SELECT event_id, partner_id, amount_cents FROM streamguard_analytics.orders_realtime WHERE event_id = @id'
```

If the query is empty, allow delivery time and check the processor’s Cloud Run logs and the raw push subscription backlog. Quarantine records are subject to the bucket’s 30-day lifecycle policy.
