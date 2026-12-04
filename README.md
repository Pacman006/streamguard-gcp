# StreamGuard GCP | Customer case study

[Download the three-minute demo (MP4)](https://github.com/Pacman006/streamguard-gcp/releases/download/v0.1.0/streamguard-demo.mp4)

The video shows local ingestion, schema-drift quarantine and replay, followed by a live BigQuery Sandbox query and verified teardown.

## Executive summary

A synthetic commerce platform receives order events from two external partners. A change in Partner B’s serialization turns integer cents into a decimal string. StreamGuard isolates those records for correction, while Partner A can keep submitting orders. A second scenario shows how a stale signing key leads to a 401 before any event is published.

| Requirement | Implementation |
| --- | --- |
| Authenticate partners | HMAC-SHA256 over the exact request bytes, partner binding, one Secret Manager secret and a five-minute cache |
| Keep good events flowing | Strict six-field contract, separate raw and dead-letter topics, asynchronous delivery |
| Repair failed events | Redacted quarantine objects, validated operator replay and stable event IDs |
| Keep the pilot small | Regional deployment, scale to zero, request-based Cloud Run and measured usage against monthly free allowances |

## Architecture

```mermaid
flowchart LR
    Partner["External partners"] -->|"HTTPS + HMAC"| Gateway
    subgraph GCP["Google Cloud · us-central1"]
        Keys["Secret Manager · regional replica"] --> Gateway["Cloud Run · gateway"]
        Gateway -->|"Valid · HTTP 200"| Raw["Pub/Sub · partner-events-raw"]
        Gateway -->|"Signed drift · HTTP 202"| DLQ["Pub/Sub · partner-events-dlq"]
        Raw -->|"OIDC push"| Processor["Cloud Run · processor"]
        Processor --> Orders["BigQuery · orders_realtime"]
        Raw -->|"Approx. 5 unsuccessful deliveries"| DLQ
        DLQ -->|"OIDC push"| Remediator["Cloud Run · remediator"]
        Remediator --> Quarantine["Cloud Storage · 30-day quarantine"]
        Profile["free_tier · 0–3 instances each<br/>enterprise · 0–20 instances each"]
        Profile -.-> Gateway
        Profile -.-> Processor
        Profile -.-> Remediator
    end
    Quarantine --> Operator["Authorized operator · validate and replay"]
    Operator --> Raw
```

## Design, security and cost

The gateway acknowledges only after Pub/Sub confirms publication. It requires a signed partner ID matching the event payload. Missing or invalid signatures return 401, and signed requests claiming another partner’s identity return 403. Signed malformed JSON retains a fingerprint only. For parseable objects the gateway and remediator redact keys named `customer_email` or `phone` at any nesting level. The quarantine bucket still requires restricted access because partners may send sensitive fields outside that list.

The processor acknowledges after persistence. Local JSONL uses a cross-process lock and atomic replacement. BigQuery uses a parameterized insert-only `MERGE` and a deterministic job identifier per event ID to share concurrent retries. Producers must keep event IDs globally unique and stable across retries. The replay CLI preserves the ID, validates the entire contract and converts a string such as `"1999.00"` to `1999` cents only when the fractional digits are zero. GCS uses a conditional create keyed by Pub/Sub message ID. The processor and remediator use internal Cloud Run ingress and OIDC-authenticated Pub/Sub push. The runtime identities have topic-, secret-, table- or bucket-scoped grants where the APIs support them. [Cloud Run ingress](https://docs.cloud.google.com/run/docs/securing/ingress) · [Pub/Sub dead lettering](https://docs.cloud.google.com/pubsub/docs/dead-letter-topics)

| Cost or security control | `free_tier` | `enterprise` |
| --- | --- | --- |
| Cloud Run | 0–3 instances per service, 1 vCPU and 512 MiB | 0–20 per service, same resources and IAM |
| Pub/Sub, GCS and Secret Manager | Two regional-persistence topics, 30-day regional storage policy, one regional secret | Same topology and retention |
| BigQuery | Regional partitioned and clustered table, 100 MiB ceiling per merge | Same query and ceiling. Benchmark or batch writes before scaling traffic |
| Monthly cost | **$0.00 target** when total eligible usage stays within all applicable billing-account allowances | Usage-based. The larger scale cap permits higher consumption |

A billing-enabled project is required. Track Cloud Run invocations and compute, Pub/Sub throughput, GCS storage and operations, Secret Manager versions and accesses, BigQuery data scanned and stored, Artifact Registry image storage, logging and egress. The instance cap and query ceiling constrain individual resources. Budget alerts inform operators about spending. Use a small pilot because per-event DML has query billing minimums and table concurrency limits. [Google Cloud Free Tier](https://docs.cloud.google.com/free/docs/free-cloud-features) · [BigQuery pricing](https://cloud.google.com/bigquery/pricing) · [BigQuery quotas](https://docs.cloud.google.com/bigquery/quotas)

## Reproduce locally

Use Python 3.12, Docker Compose 2.24 or later, k6, GNU Make and a shell that supports the commands below. The Compose stack uses the official Pub/Sub emulator, JSONL and a Docker evidence volume. It needs no Google Cloud credentials. Demo keys in `services/demo.env` are public and for local use only. Set `LOCAL_HMAC_KEYS_JSON` in a gitignored `.env` to override the local keys and export the corresponding k6 signing keys before running load tests.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r tests/requirements.txt
make test
make local-up
curl --fail --retry 10 --retry-delay 1 --retry-all-errors "http://127.0.0.1:${STREAMGUARD_PORT:-8080}/healthz"
make baseline-load
make inject-schema-drift
```

On Windows, use `py -3.12 -m venv .venv` if the launcher registers Python 3.12, and run `.venv\Scripts\python.exe -m pytest tests/unit/test_hmac_and_schema.py -v` from PowerShell. Use the repository root for Compose and Make. If port 8080 is occupied, `export STREAMGUARD_PORT=18080` for both Compose and k6. See [RB-001](runbooks/RB-001-schema-drift.md) for inspecting and replaying a quarantined event and [RB-002](runbooks/RB-002-hmac-rotation.md) for reproducing signature rejection and rotating keys.

## Demo without billing

Use an existing Google Cloud project with billing disabled and the BigQuery API enabled. The authenticated identity needs permission to read the project's billing status, create and delete BigQuery datasets, and run BigQuery jobs. Install the test requirements for the BigQuery client, then authenticate locally with Application Default Credentials.

```bash
gcloud auth application-default login
make sandbox-demo SANDBOX_PROJECT="$GOOGLE_CLOUD_PROJECT"
```

From PowerShell, with the repository's Python 3.12 virtual environment:

```powershell
& ./.venv/Scripts/python.exe -u scripts/sandbox_demo.py --project $env:GOOGLE_CLOUD_PROJECT
```

Set `GOOGLE_CLOUD_PROJECT` to the actual project ID before running the command. The script verifies that billing is disabled before it starts Compose. It uses loopback port 18081 by default. Pass `--port` to the Python command if that port is in use.

The demo isolates Partner B's signed schema drift in the local emulator, rejects an invalid signature, and replays the corrected order twice to verify deduplication. It then batch-loads the two synthetic orders into a temporary BigQuery Sandbox table in us-central1 and queries one row per partner. It deletes the temporary dataset and the demo's Compose resources on exit. The full Cloud Run deployment uses a billing-enabled project. [BigQuery Sandbox limits](https://docs.cloud.google.com/bigquery/docs/sandbox)

## Deploy to Google Cloud

From the repository root, use an authenticated gcloud and Terraform deployment identity with permission to enable APIs, create resources and bindings, and act as the four service accounts. Set `GOOGLE_CLOUD_PROJECT` to your billing-enabled pilot project. The first command set creates a regional image repository outside the application Terraform stack. Run it once per project.

```bash
set -e
: "${GOOGLE_CLOUD_PROJECT:?Set the billing-enabled pilot project ID}"
export CLOUDSDK_CORE_DISABLE_PROMPTS=1
export TF_VAR_project_id="$GOOGLE_CLOUD_PROJECT"
gcloud services enable serviceusage.googleapis.com artifactregistry.googleapis.com --project "$GOOGLE_CLOUD_PROJECT"
gcloud artifacts repositories create streamguard --repository-format=docker --location=us-central1 --project "$GOOGLE_CLOUD_PROJECT"
gcloud auth configure-docker us-central1-docker.pkg.dev --quiet

image_root="us-central1-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/streamguard"
for svc in ingest-gateway stream-processor dlq-remediator; do
  docker build --platform linux/amd64 -f "services/$svc/Dockerfile" -t "$image_root/$svc:pilot" .
  docker push "$image_root/$svc:pilot"
done
export IMAGE_ROOT="$image_root"
TF_VAR_images="$(python - <<'PYTHON'
import json, os, subprocess

root = os.environ["IMAGE_ROOT"]
images = {}
for svc in ("ingest-gateway", "stream-processor", "dlq-remediator"):
    ref = f"{root}/{svc}:pilot"
    digests = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", ref],
        text=True,
    )
    images[svc] = next(item for item in json.loads(digests) if item.startswith(f"{root}/{svc}@"))
print(json.dumps(images))
PYTHON
)"
export TF_VAR_images
make tf-validate
make tf-plan
terraform -chdir=terraform/envs/dev apply -input=false -auto-approve
```

After Terraform creates the secret, add the initial key JSON using the command in [RB-002](runbooks/RB-002-hmac-rotation.md). Store actual partner keys outside Git and Terraform state. Once the key version and IAM grants are active, use the `ingest_url` Terraform output as `GATEWAY_URL` for a controlled smoke test with the provisioned keys.

## Verification evidence

| Check | Evidence |
| --- | --- |
| Expected application behavior | [Passing pytest suite](evidence/pytest-passing.txt) |
| Two intentionally wrong expectations | [Incident pytest suite](evidence/pytest-intentional-failures.txt) |
| Infrastructure formatting and provider schema | [Terraform evidence](evidence/terraform-validation.txt) |
| Compose, k6 and replay | [Local emulator evidence](evidence/local-emulator.txt) |
| No-billing demo and teardown | [BigQuery Sandbox evidence](evidence/bigquery-sandbox.txt) |

Standard CI runs the passing suite, Terraform checks and a Trivy filesystem scan for configuration and secrets. Run `make test-failures` separately to reproduce the incorrect expectations. Pytest exits 1 when both incident assertions demonstrate the expected 202 and 401 responses.

## Results

| Measure | Local simulation | Live GCP Cloud Results |
| --- | --- | --- |
| Request isolation | k6 verified 12 baseline accepts and, during drift, 6 Partner A accepts and 6 Partner B quarantines. Pytest showed stale-key rejection | Cloud deployment pending |
| Quarantine and replay | The emulator persisted 6 Partner B quarantine objects and a separately forwarded raw delivery failure. Pytest checks nested redaction and coercion | GCS lifecycle, OIDC delivery and operator replay pending |
| Idempotency | Two replays of the same Partner B event produced one corrected JSONL row | Streaming persistence and BigQuery retries pending |
| No-billing batch analytics | Two synthetic orders were exported from the local sink | BigQuery Sandbox in us-central1 returned one order per partner, with 1,200 and 1,999 cents respectively. The temporary dataset was deleted and returned HTTP 404 |

## Lessons learned

Authenticate before writing to a shared queue. Quarantine can preserve enough context for recovery even when the original bytes must be discarded. Replay needs the same contract as ingestion and a stable event ID across delivery attempts. Emulator and unit results establish application behavior. A billing-enabled pilot establishes IAM behavior, cloud throughput and actual costs.

The [three-minute demo script](docs/demo-video-script.md) follows request acceptance, isolation, recovery and verification.
