PYTHON ?= python
TF_DIR := terraform/envs/dev

.PHONY: local-up local-down test test-failures baseline-load inject-schema-drift replay tf-validate tf-plan sandbox-demo
local-up:
	docker compose up --build -d
local-down:
	docker compose down
test:
	$(PYTHON) -m pytest tests/unit/test_hmac_and_schema.py -v
test-failures:
	$(PYTHON) -m pytest tests/unit/test_incident_failures.py -v
baseline-load:
	k6 run tests/load/k6_schema_drift.js
inject-schema-drift:
	k6 run -e INJECT_DRIFT=true tests/load/k6_schema_drift.js
replay:
	docker compose exec -T dlq-remediator python replay.py "$(RECORD)" $(REPLAY_FLAGS)
tf-validate:
	terraform fmt -check -recursive terraform
	terraform -chdir=$(TF_DIR) init -backend=false -input=false
	terraform -chdir=$(TF_DIR) validate
tf-plan:
	terraform -chdir=$(TF_DIR) init -input=false
	terraform -chdir=$(TF_DIR) plan -input=false
sandbox-demo:
	$(PYTHON) -u scripts/sandbox_demo.py --project "$(SANDBOX_PROJECT)"
