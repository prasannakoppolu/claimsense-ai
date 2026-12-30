# ClaimSense AI: Runbook

For the person operating ClaimSense after handover. Every procedure says **when** to use it, **who** may run it, the **steps** (local Docker Compose, and AWS where it differs), how to **verify** it worked, and how to **undo** it. Each procedure leaves records in the audit trail.

| # | Procedure | Typical owner (RACI) |
|---|---|---|
| 1 | [Add a user](#1-add-a-user) | Claims Ops Manager requests · Platform runs |
| 2 | [Roll back a deployment](#2-roll-back-a-deployment) | Platform / on-call |
| 3 | [Escalate a flagged claim manually](#3-escalate-a-flagged-claim-manually) | Assigned licensed adjuster |
| 4 | [Update the policy corpus](#4-update-the-policy-corpus) | Claims QA Lead approves · Platform runs |
| – | [Responding to the alarm](#responding-to-the-alarm) | On-call |

## The system in one minute

| Component | Local address | What it does | Its audit trail |
|---|---|---|---|
| `api` (co-pilot API) | http://localhost:8000 (`/docs`) | Authenticates users, checks RBAC, runs the agents, returns draft decisions | `var/audit/copilot-api.jsonl` |
| `data-access` (boundary) | http://localhost:8001 (MCP at `/mcp`) | The only way into claims, policies and documents; re-checks every call | `var/audit/data-access.jsonl` |
| Prometheus | http://localhost:9090 | Scrapes `/metrics`, evaluates the alarm `ClaimSenseHighErrorRate` | – |
| Grafana | http://localhost:3000 | Dashboard **"ClaimSense: operations"** (error rate, call volume, p95 latency, alarm) | – |

```bash
make up                                  # api + data-access (single command)
docker compose --profile ops up -d       # + Prometheus and Grafana
make smoke                               # 8 HTTP checks: the quickest "is it working?"
make verify-audit                        # both audit trails intact?
```

On AWS the same images run on ECS Fargate behind an Application Load Balancer. The dashboard and alarm are `infra/aws/observability.yaml` (CloudWatch dashboard `claimsense-operations`, alarm `ClaimSenseHighErrorRate` → SNS topic `claimsense-alarms`).

---

## 1. Add a user

**When:** a new adjuster, supervisor or auditor needs access, or someone changes region.
**Who:** requested by the Claims Ops Manager, run by Platform. Only assigned adjusters ever see a claim, so adding a user grants nothing until claims are assigned to them.

**Decide the role first.**

| Role | Sees | Can confirm decisions | Can read the audit trail |
|---|---|---|---|
| `ADJUSTER` | claims assigned to them | yes, their own claims | no |
| `SUPERVISOR` | claims in their regions | no | yes |
| `AUDITOR` | no claim content at all | no | yes |

**Steps (local / synthetic identity store)**

```bash
python scripts/add_user.py --user-id ADJ-404 --role ADJUSTER --regions CENTRAL --mint-token
```

The script refuses invalid input: bad ID format, an ID prefix that doesn't match the role, unknown regions, an auditor with regions, or a duplicate user. It prints a 60-minute token for verification.

**Steps (AWS / Cognito, ADR-033)**

Add the user to the dataset's `users.json` with `scripts/add_user.py --users-file data/<dataset>/users.json` (same checks as above), then create them in the user pool:

```bash
python scripts/aws/create_users.py --users-file data/client_sample/users.json --only heidi
```

The script creates the user with a one-time temporary password (printed once; hand it over privately), and puts them in exactly one role group (`role-ADJUSTER`, `role-SUPERVISOR`, `role-AUDITOR`) and one `region-<REGION>` group per region. That's where the services read role and regions from. On first sign-in, Cognito's page asks the user to choose their own password. A user in no role group, or in two, is refused by the services.

**Change a role or region on AWS:** `aws cognito-idp admin-remove-user-from-group` / `admin-add-user-to-group` with the group names above. It takes effect at the user's next sign-in (tokens last 60 minutes).

**Verify**

```bash
TOKEN=$(python scripts/mint_token.py ADJ-404)
curl -s localhost:8000/claims -H "Authorization: Bearer $TOKEN"   # 200, empty list until claims are assigned
curl -s -o /dev/null -w "%{http_code}\n" -X POST localhost:8000/claims/CLM-3001/decision \
  -H "Authorization: Bearer $TOKEN"                                # 403: not their claim
```

The audit trail shows `ADJ-404 LIST_CLAIMS GRANTED` and `ADJ-404 GET_DECISION DENIED`.

**Verify on AWS:** the person signs in at the console URL and sees only their own claims; a claim that isn't theirs shows "Refused: not entitled (HTTP 403)".

**Undo:** remove the entry from the dataset's `users.json`. On AWS: `aws cognito-idp admin-disable-user --user-pool-id <pool> --username heidi` and `admin-user-global-sign-out` (their refresh token stops working; an access token already issued expires within 60 minutes). Locally, for immediate cut-off, rotate `CLAIMSENSE_JWT_SECRET` and restart both services (this signs everyone out).

---

## 2. Roll back a deployment

**When:** the alarm `ClaimSenseHighErrorRate` fires after a release, `make smoke` fails after a deploy, or the evaluation gate result for the running version turns out to be wrong.
**Who:** Platform or whoever is on call. No approval is needed to roll **back**; rolling forward again needs a green CI run.

Releases are container image tags (`claimsense-api:<version>`); compose reads `CLAIMSENSE_IMAGE_TAG`. Configuration lives in the environment, so a bad *configuration* release is rolled back the same way: redeploy the previous tag with the previous environment.

**Steps (local / compose)**

```bash
docker image ls claimsense-api                     # find the last good tag (e.g. 0.5.0)
CLAIMSENSE_IMAGE_TAG=0.5.0 docker compose up --detach --no-deps --force-recreate --wait api data-access
```

**Steps (AWS / ECS, ADR-032)**

Every release is an immutable image tag (`sha-<commit>`) in the `claimsense` registry. Redeploy the last good one; the script doesn't rebuild a tag that's already there:

```bash
aws ecr describe-images --repository-name claimsense \
  --query 'reverse(sort_by(imageDetails,&imagePushedAt))[:5].[imageTags[0],imagePushedAt]' --output table
IMAGE_TAG=sha-<last good> scripts/aws/deploy.sh      # all three services move to that release together
```

ECS also rolls back by itself if a new release never becomes healthy (deployment circuit breaker), so a release that fails its health checks undoes itself; the alarm catches one that starts but answers with errors. For a bad *secret* (e.g. a mis-rotated service-token secret), fix the value in Secrets Manager and restart: `aws ecs update-service --cluster claimsense --service <api|data-access|console> --force-new-deployment`.

**Verify**: all three must hold:
1. `make smoke` passes (8/8). On AWS: sign in to the console, open a claim and get a decision.
2. Grafana (or the CloudWatch dashboard `claimsense-operations`): error rate back under 5%.
3. Alarm `ClaimSenseHighErrorRate` back to **inactive / OK**.

That point is "verified recovery". Record its time in the incident report (template: `docs/milestone-5/incident-drill/incident-report.md`).

**Rehearsed:** `make drill` runs this whole procedure against a deliberate bad release, with the real alarm. Latest recorded result: detected in 38 s, verified recovery in 93 s (`docs/milestone-5/incident-drill/`). That run used `--mode processes` (the services and the Prometheus binary as local processes, because the build workspace could not pull container images); `make drill` uses `--mode compose` with the same steps, and CI runs it on every change.

**Note (from the drill):** the service-token secret (`CLAIMSENSE_SERVICE_JWT_SECRET`) must be the same for `api` and `data-access`. Rotate it in **one** secret read by both, then restart both; never change it per service.

---

## 3. Escalate a flagged claim manually

**When:** an adjuster decides a claim must go to a specialist (`ESCALATE`) or to the Special Investigations Unit (`REFER_SIU`), whatever the co-pilot drafted. This also applies while the model is unavailable and every draft is an `ESCALATE` fallback, or when a draft is flagged in review.
**Who:** **only the assigned licensed adjuster.** Supervisors and auditors are refused (RBAC), and the identity comes from the token, never from the request.

**Steps**

```bash
python scripts/escalate_claim.py --claim CLM-3036 --to REFER_SIU \
  --reason "Photos predate the loss; refer to SIU" --as-user ADJ-101
```

This uses the normal API, with no back door:
1. `POST /claims/{id}/decision` fetches the latest draft.
2. `POST /claims/{id}/adjuster-decision` records `OVERRIDE` with the reason. Send a new `Idempotency-Key` per decision; reuse the same key to retry safely.

The equivalent calls with `curl`:

```bash
TOKEN=$(python scripts/mint_token.py ADJ-101)
DRAFT=$(curl -s -X POST localhost:8000/claims/CLM-3036/decision -H "Authorization: Bearer $TOKEN" | jq -r .draft_id)
curl -s -X POST localhost:8000/claims/CLM-3036/adjuster-decision -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: $(uuidgen)" -H "Content-Type: application/json" \
  -d "{\"draft_id\":\"$DRAFT\",\"action\":\"OVERRIDE\",\"final_outcome\":\"REFER_SIU\",\"override_reason\":\"...\"}"
```

**Verify:** the response says `"status": "CONFIRMED"` with your outcome. Both audit trails show `CONFIRM_DECISION GRANTED` for the adjuster and the claim. Hand the claim to SIU or the specialist through the client's existing referral queue: ClaimSense records the decision but does not route work.

**Undo:** a confirmed decision is final by design (no new drafts are accepted, `409 STATE_CONFLICT`). Re-opening is a CMS action outside ClaimSense, done by the Claims Ops Manager.

---

## 4. Update the policy corpus

**When:** the client issues new policy wording (a new wording version), or a clause's text changes.
**Who:** the Claims QA Lead approves the wording and the evaluation result; Platform installs it.

Wording versions are immutable: a change is always a **new** version (e.g. `PM-2027.1`).

**Steps**

```bash
# 1. Export the new wording from the policy administration system as JSON (WordingExport contract).
# 2. Check it (no changes made):
python scripts/update_corpus.py new-wording.json
# 3. Install it (the current file is kept as policy_clauses.previous.json):
python scripts/update_corpus.py new-wording.json --install
# 4. Re-run the evaluation gate with the model; it must pass before deploying:
python -m claimsense.evals --repeats 3
# 5. Open a pull request with the new file; CI runs the gate again; merge; deploy as usual.
```

The check refuses an update that:
- doesn't match the contract;
- reuses an installed version;
- removes a clause that the decision rules (PM-1.2, PM-3.2, PM-5.2, PM-6.1) or the evaluation suite depend on;
- has a clause that can't be found by searching for its own ID.

Policies point at their wording version (`Policy.wording_version`). If old policies still use the previous version, keep serving it until they renew; raise that with the Claims QA Lead.

**Verify:** the gate passes, and a decision on a claim whose policy uses the new wording cites the new clause IDs (`retrieved_clause_ids` in the response).

**Undo:** `cp evals/fixtures/policy_clauses.previous.json evals/fixtures/policy_clauses.json`, then redeploy (procedure 2 if already released).

---

## Responding to the alarm

**`ClaimSenseHighErrorRate`**: more than 5% of co-pilot API calls are returning 5xx. In the drill configuration the window is 1 minute with a 30 s hold; production uses 5 minutes with a 2-minute hold.

1. Open the dashboard. Is the boundary failing too (`claimsense_http_requests_total{service="data-access"}` 5xx), or refusing the API (401s on the boundary)?
2. Was there a release in the last hour? Then **roll back** (procedure 2). Don't debug first.
3. No release? Check that both containers are healthy (`docker compose ps`) and their logs (`docker compose logs api data-access`). A wave of boundary 401s means the service secrets differ.
4. While degraded, adjusters keep working: every decision that can't be made returns `ESCALATE` with a reason, never a guess. Use procedure 3 for claims that can't wait.
5. After verified recovery, write the incident report and link it from the risk register.

**Other signals to watch (no alarm yet):**
- **Fallback share rising** (`claimsense_decisions_total{basis="deterministic_fallback"}`): the model is failing or its citations aren't verifying. Check the OpenAI status and the agents' timeouts.
- **p95 latency above 60 s** (SC-2).
