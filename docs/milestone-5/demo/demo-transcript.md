# ClaimSense AI: live demonstration

Co-pilot API `http://localhost:8000` · data access boundary `http://localhost:8001` · synthetic data only.

## 1. Both services are up

_What to notice: the co-pilot reaches claim data only through a separate boundary service_

- ✅ co-pilot API healthy
- ✅ data access boundary healthy

## 2. An adjuster sees only their own claims

_What to notice: RBAC in code, not a prompt_

- ✅ ADJ-101 sees 25 claims, all assigned to ADJ-101

## 3. A lapsed policy (CLM-3026)

_What to notice: decided by a code rule; no model call; the clause it rests on is cited_

  outcome **DENY** · basis `deterministic_rule` · rule: policy not in force on the loss date (PM-1.2)
- ✅ DENY by deterministic rule, no agent judgments
- ✅ still a draft: a licensed adjuster must confirm

## 4. A normal claim (CLM-3036)

_What to notice: a model verdict cites retrieved clauses; if the model is unavailable the answer is a clearly labelled ESCALATE, never a guess_

  outcome **ESCALATE** · basis `deterministic_fallback`
  fallback reason: policy_coverage: OpenAIError: Missing credentials. Please pass an `api_key`, `workload_identity`, `admin_api_k
  computed in code: in force True, net payable $6754.00, deductible $500
- ✅ typed basis returned

## 5. A different adjuster asks for the same claim

_What to notice: 403 with no claim data; no agent ran_

  HTTP 403 `{"code": "FORBIDDEN", "message": "not entitled to this resource", "correlation_id": "demo-238383-adj202"}`
- ✅ refused, nothing leaked

## 6. No token

_What to notice: every route needs a valid token_

- ✅ HTTP 401 UNAUTHENTICATED

## 7. The same rules over MCP

_What to notice: an adjuster's own assistant uses the boundary's MCP server, under the same RBAC and audit_

- ✅ ADJ-101 reads CLM-3036 over MCP
- ✅ ADJ-202 over MCP: Error executing tool get_claim: FORBIDDEN: not entitled to this resource

## 8. The licensed adjuster confirms the draft

_What to notice: only the human can finalise; a retry is safe_

- ✅ confirmed as ESCALATE
- ✅ retry with the same key is a replay, not a duplicate

## 9. The auditor traces the refused request

_What to notice: every call is recorded, granted or denied, with user, action and resource_

  copilot-api · ADJ-202 · GET_DECISION · CLM-3036 · **DENIED** · claim not found or not entitled
- ✅ refusal is in the audit trail
- ✅ an adjuster cannot read the audit trail

## 10. Operations

_What to notice: the metrics behind the dashboard (error rate, call volume, p95 latency) and the alarm; Grafana on :3000 when the ops profile is running_

  co-pilot API calls by status so far: {'200': 6.0, '401': 1.0, '403': 2.0}
- ✅ metrics exported (scrape token required)

**Demo complete: every check passed.**
