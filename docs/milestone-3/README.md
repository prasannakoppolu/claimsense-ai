# Milestone 3 — Production agents

A working pipeline under change control. Every change is made on a branch and merged by pull request after CI.

## Deliverables

| # | Brief requirement | Where it is | Evidence |
|---|---|---|---|
| 1 | Agent set on the OpenAI Agents SDK with strict typed outputs | `src/claimsense/agents/`: **Policy Coverage Agent**, **Fraud & Consistency Agent**, **Specialist Referral Agent**; prompts in `agents/prompts/*.md` | `tests/test_agents.py`: each agent's `output_type` is a strict JSON schema; only the coverage agent has a tool |
| 2 | Container build and local orchestration; one command starts the stack | `Dockerfile` (multi-stage, non-root, healthcheck), `docker-compose.yml` | `docker compose up --build` (or `make up`); CI builds the image on every PR |
| 3 | Retrieval over the policy corpus; coverage cites the clause IDs actually retrieved | `src/claimsense/retrieval/` (BM25 + per-run `RetrievalLog`), `pipeline/verify.py` | `tests/test_retrieval_and_verify.py`, `test_pipeline.py::test_fabricated_clause_citation_is_caught` |
| 4 | CI where a failing evaluation gate blocks the image push | `.github/workflows/ci.yml`: `test` → `eval-gate` → `image` | `image` depends on `eval-gate`; the gate exits non-zero on a threshold miss **or** a missing API key |
| 5 | All four outcomes produced correctly; model verdicts distinguishable from deterministic fallback | `pipeline/compose.py` (ordered precedence rules), `outcome_source` on every response | `test_pipeline.py::test_all_four_outcomes_and_refusal_are_produced`, `test_agent_failure_returns_labelled_fallback_with_facts` |

## The three agents

| Agent class (module) | Question it answers | Output | Drives |
|---|---|---|---|
| **`PolicyCoverageAgent`** (`agents/policy_coverage_agent.py`) | Is the loss covered by the policy wording, or does an exclusion or condition apply? Searches the clause corpus and cites only clauses it retrieved. | `PolicyCoverageJudgment` | `APPROVE` / `DENY` / `ESCALATE` (ambiguous wording) |
| **`FraudConsistencyAgent`** (`agents/fraud_consistency_agent.py`) | Do the documents tell the same story (time, place, people, damage, dates)? Cites the conflicting evidence. | `FraudConsistencyJudgment` | `REFER_SIU` |
| **`SpecialistReferralAgent`** (`agents/specialist_referral_agent.py`) | Does the claim need a specialist or more evidence first: injury, total loss, missing documents, ambiguous wording? | `SpecialistReferralJudgment` | `ESCALATE` |

All three extend `JudgmentAgent` (`agents/base.py`). The base builds the OpenAI Agents SDK agent with a strict output schema and runs it with a timeout, turning any failure into a labelled outcome. A subclass only declares its name, prompt and output type (plus its tools, for the Policy Coverage Agent).

None of them chooses the final outcome. The composer in code does that (`pipeline/compose.py`).

## How a decision is made

```mermaid
flowchart LR
    A["POST /claims/{id}/decision<br/>Bearer JWT"] --> B{"Entitled?<br/>(code)"}
    B -- no --> R["403 + audit DENIED<br/>no agent built"]
    B -- yes --> C["Load this claim's file<br/>(code)"]
    C --> D["Deterministic facts<br/>dates, money, thresholds,<br/>injection detector (code)"]
    D -- "policy not in force" --> X["DENY (deterministic)"]
    D --> E["3 agents in parallel (model)<br/>Policy Coverage · Fraud & Consistency<br/>· Specialist Referral"]
    E --> F["Verify citations<br/>vs retrieval log + document text (code)"]
    F --> G["Compose outcome<br/>ordered precedence rules (code)"]
    X --> H["Idempotent draft write<br/>DRAFT_PENDING_ADJUSTER"]
    G --> H
    H --> I["DecisionResponse<br/>every value source-labelled"]
```

`outcome_source` is one of:
- `model`: the outcome rests on verified model judgment.
- `deterministic`: decided by a code rule (lapsed policy, injury, total loss, authority limit, embedded instructions).
- `deterministic_fallback`: an agent failed, timed out, or its citations failed verification. The outcome is `ESCALATE` and `fallback_reason` says why.

## Package layout

```
src/claimsense/
  config.py            settings from environment (thresholds, model ID, paths, auth)
  contracts/           typed contracts (Milestone 2) + rule_clause_ids, embedded_instruction_doc_ids
  domain/              deterministic logic: facts.py (dates, money, detector), entitlement.py
  data/                repository (CMS/PAS/DMS), drafts.py (idempotent writes), audit.py
  retrieval/           BM25 clause retrieval + per-run retrieval log
  agents/
    base.py                       JudgmentAgent: builds and runs an Agents SDK agent (timeout, typed output)
    policy_coverage_agent.py      PolicyCoverageAgent + its search_clauses tool
    fraud_consistency_agent.py    FraudConsistencyAgent
    specialist_referral_agent.py  SpecialistReferralAgent
    agent_set.py                  AgentSet: one instance of each, built fresh per decision run
    runner.py                     AgentsSdkProvider: runs the three in parallel
    context.py                    renders the claim file the agents read
    prompts/                      one Markdown instruction file per agent
  pipeline/            verify.py, compose.py, service.py (DecisionService)
  api/                 FastAPI app, JWT auth, ASGI entry point
  evals/               harness, scoring, gate CLI (python -m claimsense.evals)
```

## Run it

```bash
cp .env.example .env            # add OPENAI_API_KEY for model decisions
docker compose up --build       # single command; API on http://localhost:8000 (docs at /docs)

# in another shell
make token USER_ID=ADJ-101      # local dev token for a synthetic user
make decide USER_ID=ADJ-101 CLAIM=CLM-3003
make decide USER_ID=ADJ-202 CLAIM=CLM-3003   # -> 403, audited, no claim data

make check                      # lint + tests + eval-case validation (no network)
make eval                       # evaluation gate (needs OPENAI_API_KEY)
```

Without an API key the stack still runs. Decisions come back as `ESCALATE` / `deterministic_fallback` with the deterministic facts filled in, which shows fallback labelling in practice.

## Verified in this change

| Check | Result |
|---|---|
| `ruff check` / `ruff format --check` | clean |
| `pytest` | 123 passed (no network) |
| `scripts/validate_evals.py` | pass |
| `docker compose config` / `actionlint` | valid / clean |
| Clean-venv install of the package | prompts ship as package data |
| Live API (uvicorn, same command as the image) | 401 without token, 403 for the wrong adjuster with no claim data, draft decision for the assigned adjuster, all four calls in the audit trail |

## What is not yet evidenced, and why

- **Evaluation gate against the real model.** This workspace has no OpenAI API key, so the gate has not produced a score yet. CI fails closed until the repository secret `OPENAI_API_KEY` is added: Settings → Secrets and variables → Actions. Expect the first real run to show which prompts need tuning. That is the point of the gate.
- **Local image build.** The build workspace can't reach Docker Hub. The `image` CI job builds the same Dockerfile on GitHub's runners.
- **Pushing to ECR.** The job pushes to GHCR now. The ECR step activates once the repository variable `AWS_ROLE_ARN` (an OIDC role) is set, as part of the Milestone 4 AWS deployment.

## Tests that use scripted judgments

`tests/conftest.py::ScriptedProvider` returns fixed judgments so the pipeline can be tested without network calls. `gold_scripted_provider` derives the judgments a correct analyst would give for each eval case. It proves that the wiring and the scorer can reach every outcome and pass every case. **It is not model evidence.** The gate only ever runs `AgentsSdkProvider`.
