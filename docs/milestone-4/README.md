# Milestone 4 — Integration and access control

The trust boundary around the co-pilot. Claim data can only be reached through the **data access boundary**, every route demands a valid token, who may do what is decided by **RBAC in code before any agent exists**, and every call (granted or denied, on every layer) leaves a **hash-chained audit record**.

## Deliverables → evidence

| # | Deliverable | How it is met | Evidence |
|---|---|---|---|
| 1 | Data access boundary deployed and callable | `data-access` is its own service and container (`src/claimsense/data_access/`), in front of the synthetic CMS/PAS/DMS. The co-pilot reaches claim data **only** through it, over HTTP. Two interfaces: REST for the co-pilot, **MCP** at `/mcp` for interactive clients | `docker compose up` starts it on `:8001`; the CI job `image-build-smoke` starts both containers and calls the boundary on every run; `tests/test_data_access.py`, `tests/test_mcp.py` |
| 2 | Authorisation on every route; no valid token → refused | Co-pilot API: user JWT on every route except `/healthz`. Boundary REST: service JWT **and** the user's JWT. Boundary MCP: user JWT via the MCP SDK's token verifier | Route-coverage tests on both apps fail if any route lacks auth; missing, malformed, expired and forged tokens → `401` on every route (`tests/test_boundary_end_to_end.py`) |
| 3 | Access control in code, before any agent | `security/rbac.py`: role permissions + record-level entitlement. The co-pilot checks before building agents; the boundary re-checks every read and write | Refused requests never invoke an agent (`provider.calls == 0`); an auditor is refused before the boundary is even called; no prompt mentions permissions |
| 4 | Two-user test, both requests and responses, same claim | `scripts/two_user_test.py` runs against the live stack and records everything | **[evidence/two-user-test.md](evidence/two-user-test.md)** (+ raw JSON and both audit files); re-recorded by CI on every run |
| 5 | Audit record for every call, granted or denied, with user, action, resource | Every layer writes `AuditRecord`s, including `401`s (as `anonymous`, with the unverified subject noted). Records carry a correlation ID shared across layers and are hash-chained | `scripts/verify_audit.py` checks chains and fields independently; tamper tests in `tests/test_rbac_and_audit.py` |

## The trust boundary

```mermaid
flowchart LR
    U1["Adjuster ADJ-101<br/>user JWT"]
    U2["Adjuster ADJ-202<br/>user JWT"]
    MC["MCP client<br/>(e.g. desktop assistant)<br/>user JWT"]

    subgraph API["co-pilot API :8000"]
        A1["1 verify user JWT<br/>401 + audit if invalid"]
        A2["2 RBAC role check<br/>(security/rbac.py)"]
        A3["3 record entitlement<br/>403 + audit if not entitled"]
        AG["agents<br/>(built only after 1-3 pass)"]
    end

    subgraph DA["data access boundary :8001"]
        D1["verify service JWT<br/>+ user JWT (on-behalf-of)"]
        G["Gate: RBAC + entitlement<br/>audit GRANTED / DENIED"]
        MCP["/mcp read-only tools<br/>same Gate"]
    end

    S[("synthetic CMS · PAS · DMS")]
    AUD1[("copilot-api.jsonl<br/>hash-chained")]
    AUD2[("data-access.jsonl<br/>hash-chained")]

    U1 --> A1
    U2 --> A1
    A1 --> A2 --> A3 --> AG
    A3 -- "service JWT + user JWT<br/>+ X-Correlation-Id" --> D1
    MC -- "user JWT" --> MCP
    D1 --> G --> S
    MCP --> G
    API -. "every call" .-> AUD1
    DA -. "every call" .-> AUD2
```

Claim data crosses into the co-pilot only after **both** layers have approved the user for that claim. The co-pilot fetches the claim through the boundary (which checks entitlement and audits), then applies its own RBAC check and audits that too. Only then are agents built. A role with no decision permission, such as an auditor, is refused before the boundary is even called.

## RBAC matrix (`src/claimsense/security/rbac.py`)

| Action | ADJUSTER | SUPERVISOR | AUDITOR |
|---|---|---|---|
| `LIST_CLAIMS` | own claims | claims in region | – |
| `GET_DECISION` | own claims | claims in region | – |
| `CONFIRM_DECISION` | **own claims only** | – | – |
| `READ_CLAIM` / `READ_POLICY` / `READ_DOCUMENTS` | own claims | claims in region | – |
| `WRITE_DRAFT` (via the co-pilot) | own claims | claims in region | – |
| `READ_AUDIT` | – | yes | yes |

- **Confirmation stays with the adjuster.** Only the assigned licensed adjuster can confirm or override; a supervisor can review but not decide. Identity comes from the token, never from the request body.
- **Auditors see no claim content.** They can read the audit trail and nothing else.
- **No enumeration.** An unknown claim and a forbidden claim give the same `403`, so claim IDs can't be discovered.

Synthetic users (`data/synthetic/users.json`): `ADJ-101`, `ADJ-202` (CENTRAL), `ADJ-303` (NORTH), `SUP-900` (CENTRAL + NORTH), `AUD-500` (auditor).

## Tokens (`src/claimsense/security/tokens.py`)

| Token | Who holds it | Audience | Signed with |
|---|---|---|---|
| User JWT | a person (`sub=ADJ-101`, `role`, `regions`, `scope`) | `claimsense-api` | `CLAIMSENSE_JWT_SECRET` |
| Service JWT | the co-pilot API (`sub=svc:copilot-api`, `role=SERVICE`), minted per call, 2-minute life | `claimsense-data-access` | `CLAIMSENSE_SERVICE_JWT_SECRET` |

The two secrets are different, so a user token can never pass as a service token (tested). The boundary needs **both**: a stolen service token alone reads nothing, and a user token alone can't use the REST interface.

Milestone 4 signs locally with HS256. For AWS, the user key source becomes Cognito's JWKS (RS256) and the service secret moves to Secrets Manager; the code that consumes the `Principal` does not change.

## Audit trail (`src/claimsense/data/audit.py`)

Every record has: `audit_id`, `ts`, `layer` (`copilot-api` / `data-access` / `mcp`), `user_id`, `caller` (the service in between, if any), `action`, `resource`, `result` (`GRANTED` / `DENIED` / `ERROR`), `reason`, `correlation_id`, `run_id`, `prev_hash`, `record_hash`.

- **Refused before a route runs.** A request with a missing or invalid token is recorded as `AUTHENTICATE … DENIED` with `user_id=anonymous`. The unverified subject is noted in `reason` for investigation and never used for access.
- **One request across both layers.** A single `X-Correlation-Id` follows a request through the co-pilot into the boundary.
- **Tamper-evident.** Each record includes the previous record's hash, so editing, deleting or inserting a record breaks the chain.

Verify without running any service code:

```bash
python scripts/verify_audit.py var/audit/*.jsonl
python scripts/verify_audit.py var/audit/*.jsonl --correlation-id <id>   # follow one request across layers
```

Supervisors and auditors can also query the co-pilot's trail through the API: `GET /audit?correlation_id=…&resource=…&user_id=…`.

## MCP server (`src/claimsense/data_access/mcp_server.py`)

Streamable HTTP at `http://localhost:8001/mcp`, authenticated with a user bearer token. Tools (all read-only): `list_my_claims`, `get_claim`, `get_claim_policy`, `get_claim_documents`. Each tool calls the same `Gate` as REST, so the RBAC and the audit are identical. A refusal returns `FORBIDDEN` with no claim data. The co-pilot's own agents do **not** use MCP: they still receive only the rendered claim file (ADR-014).

Connect an MCP client with a token from `make token USER_ID=ADJ-101`, sent as the `Authorization: Bearer …` header.

## Run it

```bash
make up              # data-access :8001 + api :8000, single command (docker compose up --wait)
make smoke           # 8 HTTP checks across both services
make two-user-test   # records the two-user test into reports/two-user-test/
make verify-audit    # checks both audit trails
make down
```

## Verified in this change

| Check | Result |
|---|---|
| `ruff check` / `ruff format --check` | clean |
| `pytest` | 201 passed (no network; MCP tests run a real HTTP server) |
| `scripts/validate_evals.py` | pass |
| `actionlint` / `docker compose config` | clean / valid |
| Both services started as two processes with the compose environment, talking over HTTP | smoke **8/8**; two-user test **11/11**; both audit chains **INTACT** |

## What is not yet evidenced, and why

- **AWS deployment.** "Deployed" here means the boundary runs as its own container, starts with the stack, and is called over HTTP: locally, and in CI on every run. Deploying it to ECS needs the AWS account. The image, health checks and environment-driven configuration are ready for it, and the CI `image-push` step to ECR activates once `AWS_ROLE_ARN` is set.
- **Cognito.** Tokens are signed locally (HS256) until the Cognito user pool exists (ADR-016, ADR-022).
- **The model evaluation gate.** It still needs the `OPENAI_API_KEY` repository secret; access control does not depend on it.
