.PHONY: help install lint format test check up down token decide eval eval-docker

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

up:  ## Start the stack (single command)
	docker compose up --build -d
	@echo "API on http://localhost:8000  (docs: /docs)"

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
