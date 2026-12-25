"""HTTP API: authentication on every data route, refusals carry no claim data."""

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from claimsense.api.app import create_app
from claimsense.data.audit import InMemoryAuditLog
from claimsense.evals.harness import repository_for_case
from claimsense.pipeline import DecisionService
from claimsense.security.tokens import mint_user_token
from tests.conftest import ScriptedProvider

PUBLIC_ROUTES = {"/healthz", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def make_client(cases, retriever, settings):
    service = DecisionService(
        repository_for_case(cases["EC-001"]), ScriptedProvider(retriever), InMemoryAuditLog(), settings
    )
    return TestClient(create_app(service, settings)), service


def bearer(user, settings, role="ADJUSTER", regions=("CENTRAL",)):
    return {"Authorization": f"Bearer {mint_user_token(user, role, list(regions), settings)}"}


def test_every_data_route_requires_auth(cases, retriever, settings):
    client, _ = make_client(cases, retriever, settings)
    app = client.app
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path == "/metrics":
            assert route.endpoint.__name__ == "scrape", "/metrics must be guarded by the scrape token"
        elif isinstance(route, APIRoute) and route.path not in PUBLIC_ROUTES:
            deps = {d.call.__name__ for d in route.dependant.dependencies}
            assert "current_principal" in deps, f"{route.path} has no auth dependency"


def test_missing_token_is_401_and_audited(cases, retriever, settings):
    client, service = make_client(cases, retriever, settings)
    r = client.post("/claims/CLM-1001/decision")
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHENTICATED"
    assert service.audit.records()[-1].result == "DENIED"


def test_tampered_token_is_401(cases, retriever, settings):
    client, _ = make_client(cases, retriever, settings)
    token = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], settings) + "x"
    assert client.post("/claims/CLM-1001/decision", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_other_adjuster_gets_403_with_no_claim_data(cases, retriever, settings):
    client, _ = make_client(cases, retriever, settings)
    r = client.post("/claims/CLM-1001/decision", headers=bearer("ADJ-202", settings))
    assert r.status_code == 403
    assert set(r.json()) == {"code", "message", "correlation_id"}
    assert "Main St" not in r.text and "3850" not in r.text


def test_assigned_adjuster_gets_a_draft_decision(cases, retriever, settings):
    client, _ = make_client(cases, retriever, settings)
    r = client.post("/claims/CLM-1001/decision", headers=bearer("ADJ-101", settings))
    assert r.status_code == 200
    body = r.json()
    assert body["outcome"] == "APPROVE" and body["outcome_source"] == "model"
    assert body["deterministic"]["source"] == "deterministic"
    assert body["requires_adjuster_confirmation"] is True


def test_claim_list_shows_only_entitled_claims(cases, retriever, settings):
    client, _ = make_client(cases, retriever, settings)
    assert client.get("/claims", headers=bearer("ADJ-202", settings)).json()["items"] == []
    assert [c["claim_id"] for c in client.get("/claims", headers=bearer("ADJ-101", settings)).json()["items"]] == [
        "CLM-1001"
    ]


def test_openapi_exposes_three_distinct_basis_types(cases, retriever, settings):
    client, _ = make_client(cases, retriever, settings)
    schema = client.get("/openapi.json").json()["components"]["schemas"]
    basis = schema["DecisionResponse"]["properties"]["basis"]
    assert basis["discriminator"]["propertyName"] == "kind"
    assert {"ModelVerdict", "DeterministicRule", "DeterministicFallback"} <= set(schema)
