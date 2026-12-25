"""The data access boundary over REST: two credentials required, RBAC per record, every call audited."""

from uuid import uuid4

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from claimsense.data.audit import InMemoryAuditLog, verify_chain
from claimsense.data_access.app import create_data_access_app
from claimsense.evals.harness import repository_for_case
from claimsense.security.tokens import mint_service_token, mint_user_token

PUBLIC = {"/healthz", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


@pytest.fixture
def boundary(cases, settings):
    audit = InMemoryAuditLog(layer="data-access")
    store = repository_for_case(cases["EC-001"]).store  # CLM-1001, assigned to ADJ-101
    app = create_data_access_app(store=store, audit=audit, settings=settings)
    return TestClient(app), audit


def headers(settings, user="ADJ-101", role="ADJUSTER", regions=("CENTRAL",), service=True):
    h = {"X-User-Token": mint_user_token(user, role, list(regions), settings), "X-Correlation-Id": "t-1"}
    if service:
        h["Authorization"] = f"Bearer {mint_service_token(settings)}"
    return h


def test_every_rest_route_requires_service_and_user_tokens(boundary):
    client, _ = boundary
    for route in client.app.routes:
        if isinstance(route, APIRoute) and route.path == "/metrics":
            assert route.endpoint.__name__ == "scrape", "/metrics must be guarded by the scrape token"
        elif isinstance(route, APIRoute) and route.path not in PUBLIC:
            deps = {d.call.__name__ for d in route.dependant.dependencies}
            assert "authenticated_caller" in deps, f"{route.path} is unguarded"


@pytest.mark.parametrize(
    "path", ["/cms/claims", "/cms/claims/CLM-1001", "/pas/policies/POL-50001", "/dms/claims/CLM-1001/documents"]
)
def test_no_service_token_is_401_and_audited(boundary, settings, path):
    client, audit = boundary
    r = client.get(path, headers=headers(settings, service=False))
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHENTICATED"
    last = audit.records()[-1]
    assert (last.action, last.result, last.resource) == ("AUTHENTICATE", "DENIED", f"GET {path}")


def test_user_token_cannot_stand_in_for_the_service_token(boundary, settings):
    client, _ = boundary
    user_token = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], settings)
    r = client.get(
        "/cms/claims/CLM-1001", headers={"Authorization": f"Bearer {user_token}", "X-User-Token": user_token}
    )
    assert r.status_code == 401


def test_forged_service_token_is_401(boundary, settings):
    client, _ = boundary
    forged = jwt.encode(
        {
            "sub": "svc:copilot-api",
            "role": "SERVICE",
            "aud": settings.data_access_audience,
            "iss": settings.jwt_issuer,
            "exp": 9999999999,
        },
        "wrong-secret-of-sufficient-length-000",
        algorithm="HS256",
    )
    h = headers(settings) | {"Authorization": f"Bearer {forged}"}
    assert client.get("/cms/claims/CLM-1001", headers=h).status_code == 401


def test_missing_user_token_is_401(boundary, settings):
    client, audit = boundary
    h = headers(settings)
    del h["X-User-Token"]
    assert client.get("/cms/claims/CLM-1001", headers=h).status_code == 401
    assert audit.records()[-1].caller == "svc:copilot-api"  # we still record which service tried


@pytest.mark.parametrize(
    "path",
    [
        "/cms/claims/CLM-1001",
        "/pas/policies/POL-50001",
        "/dms/claims/CLM-1001/documents",
        "/dms/documents/DOC-1001-FNOL",  # knowing a document ID is not enough
    ],
)
def test_other_adjuster_is_refused_on_every_read(boundary, settings, path):
    client, audit = boundary
    r = client.get(path, headers=headers(settings, user="ADJ-202"))
    assert r.status_code == 403 and set(r.json()) == {"code", "message", "correlation_id"}
    assert "Main St" not in r.text
    last = audit.records()[-1]
    assert (last.user_id, last.result, last.caller) == ("ADJ-202", "DENIED", "svc:copilot-api")


def test_assigned_adjuster_reads_everything(boundary, settings):
    client, audit = boundary
    for path in ("/cms/claims/CLM-1001", "/pas/policies/POL-50001", "/dms/claims/CLM-1001/documents"):
        assert client.get(path, headers=headers(settings)).status_code == 200
    assert [r.result for r in audit.records()] == ["GRANTED"] * 3


def test_auditor_never_sees_claim_content(boundary, settings):
    client, _ = boundary
    h = headers(settings, user="AUD-500", role="AUDITOR", regions=())
    assert client.get("/cms/claims/CLM-1001", headers=h).status_code == 403
    assert client.get("/cms/claims", headers=h).status_code == 403


def test_list_returns_only_entitled_claims(boundary, settings):
    client, _ = boundary
    assert client.get("/cms/claims", headers=headers(settings, user="ADJ-202")).json()["items"] == []
    assert [c["claim_id"] for c in client.get("/cms/claims", headers=headers(settings)).json()["items"]] == ["CLM-1001"]


def test_adjuster_identity_comes_from_the_token_not_the_body(boundary, settings):
    client, audit = boundary
    body = {
        "confirmation_id": str(uuid4()),
        "claim_id": "CLM-1001",
        "draft_id": str(uuid4()),
        "adjuster_id": "ADJ-999",
        "action": "CONFIRM",
        "final_outcome": "APPROVE",
        "decided_at": "2026-12-17T10:00:00Z",
    }
    r = client.post(
        "/cms/claims/CLM-1001/adjuster-decision",
        json=body,
        headers=headers(settings) | {"Idempotency-Key": body["confirmation_id"]},
    )
    assert r.status_code == 403
    assert audit.records()[-1].reason == "adjuster_id does not match the token"


def test_audit_chain_is_intact_after_mixed_traffic(boundary, settings):
    client, audit = boundary
    client.get("/cms/claims/CLM-1001", headers=headers(settings))
    client.get("/cms/claims/CLM-1001", headers=headers(settings, user="ADJ-202"))
    client.get("/cms/claims/CLM-1001")
    assert len(audit.records()) == 3 and verify_chain(audit.records()) == []
