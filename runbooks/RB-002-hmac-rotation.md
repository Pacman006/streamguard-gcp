# RB-002 | HMAC key rotation

**Trigger** A partner reports HTTP 401 or Cloud Logging shows an increase in `signature_rejected` for that partner.

## Triage

Check the header format `X-Signature-256: sha256=<hex digest>`, the `X-Partner-ID` and the exact transmitted request bytes. HMAC changes if a JSON serializer rewrites whitespace or line endings. Confirm the sender is using the intended secret. Application logs contain partner IDs for correctly formatted signature attempts. Keep keys, request bodies and signatures out of incident notes.

```bash
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="ingest-gateway" AND jsonPayload.message="signature_rejected" AND jsonPayload.partner_id="partner-a"' --freshness=1h --limit=20
python -m pytest tests/unit/test_incident_failures.py -v -k hmac_signature
```

The pytest command is expected to exit 1 with actual HTTP 401. Requests rejected before authentication never reach the raw or dead-letter topic.

## Initial setup and planned rotation

Use an authorized Secret Manager operator and provision keys over your existing secure channel. Each JSON object key is a partner ID and its value is either a UTF-8 string of at least 32 bytes or an array of one or two such strings. Generate independent high-entropy keys. Every version must include the complete partner map. Use a managed credential file outside the checkout and restrict it to the operator. Set `KEYS_FILE` to its path and `GOOGLE_CLOUD_PROJECT` to the deployment project.

```bash
set -e
: "${GOOGLE_CLOUD_PROJECT:?Set the deployment project}"
: "${KEYS_FILE:?Set the path to the secured complete JSON key map}"
gcloud secrets versions add streamguard-partner-hmac-keys \
  --project "$GOOGLE_CLOUD_PROJECT" --data-file "$KEYS_FILE" --quiet
gcloud secrets versions list streamguard-partner-hmac-keys \
  --project "$GOOGLE_CLOUD_PROJECT" --limit=5
```

1. For first setup, upload the complete initial map with one key per partner. Verify a signed sample reaches raw.
2. For rotation, upload the complete map with `[new, old]` for the rotating partner. Wait at least five minutes for warm gateway caches to expire. Verify an independently signed test with each key.
3. Move the partner to the new key. Verify 200 responses using uniquely identified synthetic events and check logs for rejection spikes.
4. Upload a complete map containing only the new key for the rotating partner. Wait another cache TTL. Confirm the current key returns 200 and the retired key returns 401. After the rollback window, retire versions containing the old key according to your incident policy.

## Rollback and compromise

For a planned rotation with a healthy old key, publish the last known-good map as a new latest version and allow cache expiry. Disabling the current latest version alone can make key lookups fail and return 503. If the old key is compromised, publish a map without it and coordinate a cutover. Replace the serving revision and verify traffic has drained from older revisions if cache expiry is too slow for containment.

Close the incident when legitimate traffic returns to baseline, the retired key is rejected and Secret Manager version IDs are recorded. Keys and signatures stay in the approved secret-handling channel.
