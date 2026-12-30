.PHONY: help install lint format test check up down smoke two-user-test verify-audit ops-up drill demo build-evals token decide eval eval-docker up-client ui ui-client ui-up backtest aws-deploy

PY ?= python
USER_ID ?= ADJ-101
CLAIM ?= CLM-3001

help:  ## List targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

install:  ## Install the package with dev tools
	$(PY) -m pip install -e ".[dev]"

lint:  ## Lint and check formatting
	ruff check src tests scripts
	ruff format --check src tests scripts

format:  ## Auto-format
	ruff format src tests scripts

test:  ## Unit and pipeline tests (no network)
	$(PY) -m pytest

check: lint test  ## Everything CI runs before the eval gate
	$(PY) scripts/validate_evals.py

up:  ## Start the stack (single command): data-access on :8001, co-pilot API on :8000
	mkdir -p var/audit && chmod a+rwx var/audit
	docker compose up --build --detach --wait
	@echo "API on http://localhost:8000 (docs: /docs) · data access boundary on http://localhost:8001 (MCP: /mcp)"

smoke:  ## Smoke-test the running stack (health, 401, 403, deterministic DENY, labelled fallback)
	$(PY) scripts/smoke_test.py --base-url http://localhost:8000

two-user-test:  ## Record the two-user access test against the running stack
	$(PY) scripts/two_user_test.py --api-url http://localhost:8000 --audit-dir var/audit --out reports/two-user-test

verify-audit:  ## Independently verify both audit trails (hash chains, required fields)
	$(PY) scripts/verify_audit.py var/audit/*.jsonl

ops-up:  ## Start Prometheus (:9090) and Grafana (:3000) alongside the stack
	docker compose --profile ops up --detach --no-build --wait

drill:  ## Incident drill: bad release -> alarm -> rollback -> verified recovery (Docker)
	$(PY) scripts/incident_drill.py --mode compose --out reports/incident-drill

demo:  ## Live client demonstration against the running stack
	$(PY) scripts/demo.py --api-url http://localhost:8000 --data-access-url http://localhost:8001

up-client:  ## Start the stack on the client's sample data (data/client_sample) instead of the generated set
	mkdir -p var/audit && chmod a+rwx var/audit
	CLAIMSENSE_DATASET=client_sample docker compose up --build --detach --wait
	@echo "Serving data/client_sample. Sign in as alice, bob, carol, david, eve (adjusters), frank (supervisor), grace (auditor)."

ui:  ## Demo console in the browser on http://localhost:8080 (needs the stack: make up)
	$(PY) -m claimsense.demo_ui --port 8080

ui-client:  ## Demo console for the client sample (needs make up-client)
	CLAIMSENSE_DATA_DIR=data/client_sample $(PY) -m claimsense.demo_ui --port 8080

aws-deploy:  ## Deploy (or, with IMAGE_TAG=sha-..., roll back) on AWS: docs/aws-deployment.md
	scripts/aws/deploy.sh

backtest:  ## Co-pilot vs the client's past statuses, claim by claim -> docs/client-sample/backtest.md
	$(PY) scripts/backtest_client_sample.py

ui-up:  ## Demo console as a container on http://localhost:8080 (compose "demo" profile; same dataset as the stack)
	docker compose --profile demo up --detach --no-build --wait ui
	@echo "Demo console on http://localhost:8080"

build-evals:  ## Regenerate the 150-case evaluation suite (seeded)
	$(PY) scripts/build_eval_suite.py && $(PY) scripts/validate_evals.py

down:  ## Stop the stack
	docker compose down

token:  ## Mint a local token: make token USER_ID=ADJ-101
	@$(PY) scripts/mint_token.py $(USER_ID)

decide:  ## Request a decision: make decide USER_ID=ADJ-101 CLAIM=CLM-3001
	curl -s -X POST http://localhost:8000/claims/$(CLAIM)/decision \
	  -H "Authorization: Bearer $$($(PY) scripts/mint_token.py $(USER_ID))" | $(PY) -m json.tool

eval:  ## Run the evaluation gate locally (needs OPENAI_API_KEY)
	$(PY) -m claimsense.evals --repeats 1

eval-docker:  ## Run the evaluation gate inside the image
	docker compose --profile eval run --rm eval
