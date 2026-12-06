# Solution Architecture

The diagrams below render on GitHub (Mermaid). Every arrow is numbered and labelled with the data it carries. Each box sits in one of three zones:

- 🟦 **Deterministic code**: identity, access control, dates, money, routing precedence, citation checks. Same input, same output, unit-tested.
- 🟧 **Model judgment** (OpenAI Agents SDK): three agents named for their role: the **Policy Coverage Agent** (does the wording cover the loss), the **Fraud & Consistency Agent** (do the documents agree; fraud signals) and the **Specialist Referral Agent** (injury, total loss, missing evidence). Typed, cited, and checked by code before anything leaves the system.
- ⬜ **Client systems** (synthetic stand-ins for CMS, PAS and DMS), reached only through the data access service.

## 1. Logical architecture and data flows

```mermaid
flowchart LR
    U["Licensed adjuster<br/>(browser)"]

    subgraph EDGE["AWS edge"]
        FE["Frontend SPA<br/>S3 + CloudFront"]
        IDP["Cognito<br/>user pool"]
    end

    subgraph DET["🟦 DETERMINISTIC CODE: copilot-api (ECS Fargate)"]
        AUTHN["1 AuthN<br/>verify JWT signature, expiry, audience"]
        AUTHZ["2 Entitlement gate<br/>assigned_adjuster == user<br/>OR supervisor in region"]
        AUD["Audit writer<br/>every call, granted or denied"]
        LOAD["3 Context loader<br/>claim-bound handle"]
        RULES["4 Deterministic engine<br/>in-force (policy tz, inclusive)<br/>deductible, net payable<br/>total loss (repair > 70% ACV)<br/>authority ($15,000), injury flag"]
        RET["5 Clause retrieval tool<br/>hybrid FTS + pgvector<br/>returns clause_id + text"]
        VERIFY["7 Citation verifier<br/>clause IDs ⊆ retrieved<br/>excerpts ⊆ document text"]
        COMP["8 Decision composer<br/>ADR-003 precedence<br/>fallback → ESCALATE"]
        DRAFT["9 Draft writer<br/>Idempotency-Key = run_id"]
    end

    subgraph MOD["🟧 MODEL JUDGMENT: OpenAI Agents SDK (strict typed outputs)"]
        COV["Policy Coverage Agent<br/>→ PolicyCoverageJudgment"]
        CON["Fraud & Consistency Agent<br/>→ FraudConsistencyJudgment"]
        EXP["Specialist Referral Agent<br/>→ SpecialistReferralJudgment"]
    end

    subgraph DAS["🟦 DATA ACCESS SERVICE (ECS Fargate, service JWT)"]
        GW["Adapters: CMS / PAS / DMS<br/>re-checks entitlement per read"]
    end

    subgraph CLIENT["⬜ CLIENT SYSTEMS (synthetic)"]
        CMS[("CMS<br/>claims, drafts")]
        PAS[("PAS<br/>policies, wording")]
        DMS[("DMS<br/>documents in S3")]
    end

    DB[("RDS PostgreSQL<br/>clause corpus + pgvector<br/>audit log (append-only)")]
    OAI["OpenAI API<br/>pinned model"]
    CW["CloudWatch<br/>logs, metrics, alarm"]

    U -- "F1 sign-in (username, password)" --> IDP
    IDP -- "F2 ID/access JWT" --> U
    U -- "F3 load app (HTTPS)" --> FE
    U -- "F4 GET /claims/{id}/decision + Bearer JWT" --> AUTHN
    AUTHN -- "F5 user_id, role, regions" --> AUTHZ
    AUTHZ -- "F6 lookup assignment (claim_id)" --> GW
    AUTHZ -- "F7a DENIED: 403, no claim fields" --> U
    AUTHZ -- "F7b audit record (user, action, resource, result)" --> AUD
    AUD -- "F8 INSERT audit row" --> DB
    AUTHZ -- "F9 GRANTED: claim_id" --> LOAD
    LOAD -- "F10 read claim, policy, documents" --> GW
    GW -- "F11 Claim (cms)" --> CMS
    GW -- "F12 Policy (pas)" --> PAS
    GW -- "F13 DocumentList, Document (dms)" --> DMS
    LOAD -- "F14 Claim + Policy" --> RULES
    RULES -- "F15 not in force: DENY (deterministic, no agent)" --> COMP
    RULES -- "F16 DeterministicFacts (read-only context)" --> MOD
    LOAD -- "F17 documents as untrusted, delimited data" --> MOD
    COV -- "F18 search_clauses(query, wording_version)" --> RET
    RET -- "F19 SQL search" --> DB
    RET -- "F20 [clause_id, text] + retrieved-ID log" --> COV
    MOD -- "F21 prompts / completions (TLS)" --> OAI
    MOD -- "F22 3 typed judgments" --> VERIFY
    VERIFY -- "F23 verified judgments or failure reason" --> COMP
    COMP -- "F24 DraftDecisionWrite" --> DRAFT
    DRAFT -- "F25 PUT draft-decision" --> GW
    GW -- "F26 store draft (DRAFT_PENDING_ADJUSTER)" --> CMS
    COMP -- "F27 DecisionResponse (source-labelled)" --> U
    U -- "F28 POST adjuster-decision CONFIRM/OVERRIDE" --> AUTHN
    DET -- "F29 structured logs, latency, errors" --> CW

    classDef code fill:#dbe8fb,stroke:#1a5fb4,color:#0b2545
    classDef model fill:#ffe5c7,stroke:#c25e00,color:#4a2400
    classDef sys fill:#eeeeee,stroke:#777,color:#222
    class AUTHN,AUTHZ,AUD,LOAD,RULES,RET,VERIFY,COMP,DRAFT,GW code
    class COV,CON,EXP,OAI model
    class CMS,PAS,DMS,DB sys
    style DET fill:#f2f7fe,stroke:#1a5fb4,stroke-width:3px
    style DAS fill:#f2f7fe,stroke:#1a5fb4,stroke-width:3px
    style MOD fill:#fff6ec,stroke:#c25e00,stroke-width:3px,stroke-dasharray:8 4
    style CLIENT fill:#fafafa,stroke:#777,stroke-dasharray:3 3
```

**Legend:** blue solid border = deterministic code · orange dashed border = model judgment · grey = client systems. A rendered copy is in [`img/architecture.png`](img/architecture.png).

### Data flow register

| Flow | From → To | Data | Zone | Control |
|---|---|---|---|---|
| F1–F3 | Adjuster ↔ Cognito / frontend | Credentials, JWT, static app | Edge | TLS; MFA on in Cognito |
| F4 | Adjuster → copilot-api | Claim ID + bearer JWT | Code | Every route requires a JWT; no anonymous routes |
| F5 | AuthN → entitlement | Verified claims (sub, role, regions) | Code | JWKS signature, `exp`, `aud` checked |
| F6 | Entitlement → data access | Claim ID only | Code | Returns `assigned_adjuster` and `region` |
| F7a | Entitlement → adjuster | `403 {code, message, correlation_id}` | Code | `ErrorResponse` has no claim fields; **no agent is built** |
| F7b, F8 | Entitlement → audit → RDS | user, action, resource, result, reason | Code | Append-only table; written before the response returns |
| F9–F13 | Loader → data access → CMS/PAS/DMS | `Claim`, `Policy`, `DocumentList`, `Document` | Code | Service JWT + `X-Acting-User`; entitlement re-checked on every read |
| F14–F15 | Loader → deterministic engine → composer | Dates, amounts, flags | Code | A policy not in force short-circuits: `DENY`, `outcome_source=deterministic` |
| F16–F17 | Code → agents | `DeterministicFacts`; documents in `<document id=… trust=untrusted>` blocks | Model | Agents read facts, never recompute them; document text is data, not instructions |
| F18–F20 | Policy Coverage Agent ↔ retrieval tool ↔ RDS | Query → `[clause_id, text]` | Code tool | Retrieved IDs are logged per run for F23 |
| F21 | Agents ↔ OpenAI | Synthetic claim content | Model | Pinned model and prompt version; secret in Secrets Manager |
| F22–F23 | Agents → verifier → composer | `PolicyCoverageJudgment`, `FraudConsistencyJudgment`, `SpecialistReferralJudgment` | Model → Code | Any ungrounded citation → judgment rejected → fallback |
| F24–F26 | Composer → draft writer → CMS | `DraftDecisionWrite` | Code | Idempotent on `run_id`; never sets `CONFIRMED` |
| F27 | Composer → adjuster | `DecisionResponse` | Code | Every value labelled `deterministic`, `model` or `deterministic_fallback` |
| F28 | Adjuster → CMS (via API) | `AdjusterDecisionWrite` | Code | Only a human can confirm or override; idempotent on `confirmation_id` |
| F29 | All services → CloudWatch | Logs, p95 latency, error rate, call volume | Ops | One alarm (5xx or fallback rate) in Milestone 5 |

## 2. Where the boundary is drawn, and why

| Concern | Zone | Reason |
|---|---|---|
| Who is the user | 🟦 Code | Identity must not be negotiable by text |
| May they see this claim | 🟦 Code (twice) | Checked in the API gate and again in data access. An access rule written as a prompt is a Weak on the rubric (ADR-002, ADR-010) |
| Was the policy in force at the loss time | 🟦 Code | Compared in the policy's time zone with inclusive bounds; EC-005 tests a 21-minute boundary |
| Deductible, net payable, total loss, authority limit | 🟦 Code | One correct answer; `Decimal`, never float |
| Which clause applies, and do exclusions or endorsements bite | 🟧 Model | Depends on the wording, e.g. END-PD overriding PM-4.1 |
| Does the story hold together across documents | 🟧 Model | Narrative reading, e.g. times, places and parties in EC-009 and EC-010 |
| Is there injury, total-loss or missing-evidence exposure needing a specialist | 🟧 Model, with code flags as input | Code supplies the numbers; the model reads the medical note or the missing crime reference |
| Are the model's citations real | 🟦 Code | Set comparison against retrieval logs and document text (ADR-005) |
| Final outcome | 🟦 Code composer over model judgments | Fixed precedence makes the outcome reproducible and auditable (ADR-009) |
| Final decision | 👤 Licensed adjuster | `requires_adjuster_confirmation` is the type `Literal[True]` |

## 3. Request sequence (granted path)

```mermaid
sequenceDiagram
    autonumber
    actor A as Adjuster
    participant API as copilot-api (code)
    participant DAS as data access (code)
    participant ENG as deterministic engine (code)
    participant AG as 3 agents (model, in parallel)
    participant RET as retrieval tool (code)
    participant V as verifier + composer (code)
    A->>API: GET /claims/CLM-1001/decision (JWT)
    API->>API: verify JWT
    API->>DAS: assignment(CLM-1001)
    DAS-->>API: ADJ-101, CENTRAL
    API->>API: entitlement check + audit GRANTED
    API->>DAS: claim, policy, documents
    DAS-->>API: Claim, Policy, Document[]
    API->>ENG: compute facts
    ENG-->>API: DeterministicFacts (in force, net $3,350)
    par Policy Coverage Agent
        API->>AG: policy_coverage(facts, claim, policy, docs)
        AG->>RET: search_clauses("rear-end collision")
        RET-->>AG: PM-2.1, PM-3.1, ...
    and Fraud & Consistency Agent
        API->>AG: fraud_consistency(docs)
    and Specialist Referral Agent
        API->>AG: specialist_referral(facts, docs)
    end
    AG-->>V: typed judgments
    V->>V: verify citations, apply precedence
    V->>DAS: PUT draft-decision (Idempotency-Key = run_id)
    V-->>A: DecisionResponse: APPROVE (model), facts (deterministic), DRAFT_PENDING_ADJUSTER
    A->>API: POST adjuster-decision CONFIRM
```

**Refused path:** steps 1–4 run, then the entitlement check fails. The audit row is written as `DENIED` and a `403 ErrorResponse` is returned. No loader runs, no agent is constructed and no model call is made. The p95 target is ≤ 1 s (SC-2).

**Fallback path:** if an agent times out (20 s each), returns output that fails schema validation, or a citation fails verification, the composer returns `ESCALATE` with `outcome_source=deterministic_fallback` and a `fallback_reason`. The deterministic facts are still returned.

## 4. Composer precedence (deterministic, ADR-003)

1. `policy_in_force == false` → **DENY** (deterministic, agents skipped)
2. `FraudConsistencyJudgment.verdict == INCONSISTENT` with ≥ 2 verified conflicting citations, **or** `embedded_instruction_detected` → **REFER_SIU**
3. `injury_flag` or `total_loss` or `exceeds_authority` (code), **or** `SpecialistReferralJudgment.needs_specialist`, **or** coverage `AMBIGUOUS` → **ESCALATE**
4. Coverage `NOT_COVERED` with a verified exclusion clause → **DENY** (model)
5. Coverage `COVERED` → **APPROVE**
6. Anything else, or any verification failure → **ESCALATE** (`deterministic_fallback`)

## 5. Deployment view (AWS)

```mermaid
flowchart TB
    GH["GitHub Actions<br/>tests → eval gate → build"] -- "OIDC role, push image only if gate passes" --> ECR["ECR"]
    subgraph VPC["VPC (2 AZs)"]
        subgraph PUB["Public subnets"]
            ALB["Application Load Balancer<br/>HTTPS, ACM cert"]
            NAT["NAT gateway"]
        end
        subgraph PRIV["Private subnets"]
            API2["ECS service: copilot-api<br/>2 tasks"]
            DAS2["ECS service: data-access<br/>2 tasks (internal only)"]
            RDS["RDS PostgreSQL + pgvector"]
        end
    end
    CF["CloudFront + S3<br/>frontend"] -- "HTTPS API calls (JWT)" --> ALB
    ALB -- "HTTPS 443 → 8000" --> API2
    API2 -- "internal HTTP, service JWT + X-Acting-User" --> DAS2
    API2 -- "SQL: audit rows, clause search" --> RDS
    DAS2 -- "SQL: CMS / PAS tables" --> RDS
    DAS2 -- "GetObject: documents" --> S3D["S3: synthetic documents (DMS)"]
    API2 -- "OpenAI API via NAT" --> NAT
    ECR -- "image pull" --> API2
    ECR -- "image pull" --> DAS2
    SM["Secrets Manager<br/>OpenAI key, DB creds"] -- "secrets at task start" --> API2
    COG["Cognito"] -. "JWKS" .-> API2
    API2 -- "logs, metrics" --> CW2["CloudWatch dashboard + alarm"]
    DAS2 -- "logs, metrics" --> CW2
```

Locally, `docker compose up` starts the same two services, PostgreSQL with pgvector, and a MinIO stand-in for S3, in a single command (Milestone 3).

> **Milestone 3 note:** retrieval runs in-process (BM25) behind the same interface until RDS exists. The pgvector hybrid arrives in Milestone 4 (ADR-013).

## 6. Component inventory

| Component | Technology | Owns |
|---|---|---|
| Frontend | React (Node 20), S3 + CloudFront | Claim list, decision view showing code vs model, confirm/override |
| copilot-api | Python 3.12, FastAPI, OpenAI Agents SDK | AuthN, entitlement, audit, deterministic engine, agents, verifier, composer |
| data-access | Python 3.12, FastAPI | Typed adapters for CMS, PAS and DMS (contracts in `src/claimsense/contracts`) |
| Datastore | RDS PostgreSQL 16 + pgvector | Synthetic CMS/PAS tables, clause corpus and embeddings, append-only audit log |
| Documents | S3 | Synthetic DMS content |
| Identity | Cognito | Users ADJ-101, ADJ-202, ADJ-303, SUP-900 |
| CI/CD | GitHub Actions → ECR → ECS | The eval gate blocks the image push |
| Observability | CloudWatch | Error rate, call volume, p95 latency, fallback rate; one alarm |
