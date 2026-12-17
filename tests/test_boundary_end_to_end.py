"""Co-pilot API → HTTP → data access boundary, end to end (no network: ASGI transport).

Includes the Milestone 4 two-user test: two adjusters request the same claim; the assigned
one gets a decision, the other gets 403 with no claim data, no agent runs for the refusal,
and both layers record the attempt under the same correlation ID.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from claimsense.api.app import create_app
from claimsense.data.audit import InMemoryAuditLog, verify_chain
from claimsense.data.http_repository import HttpRepositoryProvider
from claimsense.data_access.app import create_data_access_app
from claimsense.evals.harness import repository_for_case
from claimsense.pipeline import DecisionService
from claimsense.security.tokens import mint_user_token
from tests.conftest import ScriptedProvider

CLAIM = "CLM-1001"  # assigned to ADJ-101, region CENTRAL


@pytest.fixture
def stack(cases, retriever, settings):
    boundary_audit = InMemoryAuditLog(layer="data-access")
    boundary = create_data_access_app(
        store=repository_for_case(cases["EC-001"]).store, audit=boundary_audit, settings=settings
    )
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=boundary), base_url="http://data-access")
    provider = ScriptedProvider(retriever)
    api_audit = InMemoryAuditLog(layer="copilot-api")
    service = DecisionService(HttpRepositoryProvider(settings, client=http), provider, api_audit, settings)
    return TestClient(create_app(service, settings)), provider, api_audit, boundary_audit


def bearer(settings, user, role="ADJUSTER", regions=("CENTRAL",)):
    return {"Authorization": f"Bearer {mint_user_token(user, role, list(regions), settings)}"}


def test_two_user_access_test_on_the_same_claim(stack, settings):
    client, provider, api_audit, boundary_audit = stack

    # Request 1: the assigned adjuster
    r1 = client.post(f"/claims/{CLAIM}/decision", headers=bearer(settings, "ADJ-101") | {"X-Correlation-Id": "two-1"})
    # Request 2: a different adjuster, same role and region, same claim
    r2 = client.post(f"/claims/{CLAIM}/decision", headers=bearer(settings, "ADJ-202") | {"X-Correlation-Id": "two-2"})

    assert r1.status_code == 200 and r1.json()["claim_id"] == CLAIM
    assert r2.status_code == 403
    assert r2.json() == {"code": "FORBIDDEN", "message": "not entitled to this resource", "correlation_id": "two-2"}
    assert provider.calls == 1, "no agent may run for the refused request"

    # Both attempts are in the co-pilot's audit trail...
    api = {r.correlation_id: r for r in api_audit.records() if r.action == "GET_DECISION"}
    assert (api["two-1"].user_id, api["two-1"].resource, api["two-1"].result) == ("ADJ-101", CLAIM, "GRANTED")
    assert (api["two-2"].user_id, api["two-2"].resource, api["two-2"].result) == ("ADJ-202", CLAIM, "DENIED")
    # ...and in the boundary's, under the same correlation IDs, with the calling service recorded.
    da = [r for r in boundary_audit.records() if r.correlation_id == "two-2"]
    assert [(r.user_id, r.action, r.result, r.caller) for r in da] == [
        ("ADJ-202", "READ_CLAIM", "DENIED", "svc:copilot-api")
    ]
    assert {r.action for r in boundary_audit.records() if r.correlation_id == "two-1"} == {
        "READ_CLAIM",
        "READ_POLICY",
        "READ_DOCUMENTS",
        "WRITE_DRAFT",
    }
    assert verify_chain(api_audit.records()) == [] and verify_chain(boundary_audit.records()) == []


def test_requests_without_a_valid_token_are_refused_on_every_route(stack, settings):
    client, provider, api_audit, _ = stack
    expired = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], settings, ttl_minutes=-1)
    routes = [
        ("GET", "/claims"),
        ("POST", f"/claims/{CLAIM}/decision"),
        ("POST", f"/claims/{CLAIM}/adjuster-decision"),
        ("GET", "/audit"),
    ]
    for method, path in routes:
        for headers in ({}, {"Authorization": "Bearer not-a-jwt"}, {"Authorization": f"Bearer {expired}"}):
            r = client.request(method, path, headers=headers)
            assert r.status_code == 401, (method, path, headers)
    assert provider.calls == 0
    refusals = [r for r in api_audit.records() if r.action == "AUTHENTICATE"]
    assert len(refusals) == len(routes) * 3 and all(r.result == "DENIED" for r in refusals)
    assert any("unverified sub=ADJ-101" in (r.reason or "") for r in refusals)  # expired token: who tried


def test_supervisor_in_region_can_review_but_not_confirm(stack, settings):
    client, _, _, _ = stack
    sup = bearer(settings, "SUP-900", "SUPERVISOR", ("CENTRAL",))
    draft = client.post(f"/claims/{CLAIM}/decision", headers=sup)
    assert draft.status_code == 200
    body = {"draft_id": draft.json()["draft_id"], "action": "CONFIRM", "final_outcome": draft.json()["outcome"]}
    r = client.post(
        f"/claims/{CLAIM}/adjuster-decision",
        json=body,
        headers=sup | {"Idempotency-Key": "00000000-0000-4000-8000-000000000001"},
    )
    assert r.status_code == 403


def test_assigned_adjuster_confirms_the_draft_idempotently(stack, settings):
    client, _, _, boundary_audit = stack
    adj = bearer(settings, "ADJ-101")
    draft = client.post(f"/claims/{CLAIM}/decision", headers=adj).json()
    body = {"draft_id": draft["draft_id"], "action": "CONFIRM", "final_outcome": draft["outcome"]}
    key = {"Idempotency-Key": "00000000-0000-4000-8000-000000000002"}
    first = client.post(f"/claims/{CLAIM}/adjuster-decision", json=body, headers=adj | key)
    again = client.post(f"/claims/{CLAIM}/adjuster-decision", json=body, headers=adj | key)
    assert first.status_code == 200 and first.json()["status"] == "CONFIRMED" and not first.json()["replayed"]
    assert again.status_code == 200 and again.json()["replayed"]
    # After confirmation the co-pilot can no longer write a new draft (rule D6).
    assert client.post(f"/claims/{CLAIM}/decision", headers=adj).status_code == 409
    assert any(r.action == "CONFIRM_DECISION" and r.result == "GRANTED" for r in boundary_audit.records())


def test_audit_endpoint_is_for_supervisors_and_auditors_only(stack, settings):
    client, _, _, _ = stack
    client.post(f"/claims/{CLAIM}/decision", headers=bearer(settings, "ADJ-202") | {"X-Correlation-Id": "probe"})
    assert client.get("/audit", headers=bearer(settings, "ADJ-101")).status_code == 403
    r = client.get("/audit?correlation_id=probe", headers=bearer(settings, "AUD-500", "AUDITOR", ()))
    assert r.status_code == 200
    [record] = r.json()
    assert (record["user_id"], record["action"], record["resource"], record["result"]) == (
        "ADJ-202",
        "GET_DECISION",
        CLAIM,
        "DENIED",
    )


def test_auditor_is_refused_a_decision_before_any_claim_data_is_fetched(stack, settings):
    client, provider, _, boundary_audit = stack
    r = client.post(f"/claims/{CLAIM}/decision", headers=bearer(settings, "AUD-500", "AUDITOR", ()))
    assert r.status_code == 403 and provider.calls == 0
    assert boundary_audit.records() == [], "the role check ran before the boundary was even called"


def test_same_key_with_a_different_decision_is_a_conflict(stack, settings):
    client, _, _, _ = stack
    adj = bearer(settings, "ADJ-101")
    draft = client.post(f"/claims/{CLAIM}/decision", headers=adj).json()
    key = {"Idempotency-Key": "00000000-0000-4000-8000-000000000003"}
    confirm = {"draft_id": draft["draft_id"], "action": "CONFIRM", "final_outcome": draft["outcome"]}
    override = {**confirm, "action": "OVERRIDE", "final_outcome": "DENY", "override_reason": "exclusion applies"}
    assert client.post(f"/claims/{CLAIM}/adjuster-decision", json=confirm, headers=adj | key).status_code == 200
    r = client.post(f"/claims/{CLAIM}/adjuster-decision", json=override, headers=adj | key)
    assert r.status_code == 409 and r.json()["code"] == "IDEMPOTENCY_CONFLICT"
