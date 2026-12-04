# Three-minute StreamGuard demo

Stage the Compose stack and activate the Python 3.12 virtual environment. Open the case study, tests and schema-drift runbook. Use only synthetic events and the public local keys.

| Time | Show | Say |
| --- | --- | --- |
| 0:00–0:25 | README architecture | Two partners send signed orders. Valid events flow to the processor. Signed events that violate the contract go to quarantine for operator review. The pilot is designed for us-central1 and scales to zero. |
| 0:25–0:55 | Run `make baseline-load` | Both partners are sending integer cents. The two k6 thresholds verify the expected route for each partner. |
| 0:55–1:25 | Run `make inject-schema-drift` | Partner B now sends a decimal string. Partner A continues to receive 200. Partner B receives 202 and the event lands on the DLQ. |
| 1:25–2:05 | Open a quarantined record and execute the replay steps from RB-001 | The replay tool verifies the full order, converts exact integer cents and preserves the event ID. The local sink contains one corrected order even after replay is repeated. |
| 2:05–2:35 | Run `make test-failures` | These assertions reproduce the two incorrect partner expectations. Schema drift returns 202 instead of 200. A stale signing key returns 401 before publication. |
| 2:35–3:00 | Show the evidence and results table | The evidence records what was exercised locally. A live pilot would measure authenticated Pub/Sub delivery, BigQuery writes and actual billing against the free allowances. |
