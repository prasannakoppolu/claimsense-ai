"""Operational metrics: protected scrape endpoint, the three dashboard signals, no record data in labels."""

from fastapi.testclient import TestClient

from claimsense.api.app import create_app
from claimsense.data.audit import InMemoryAuditLog
from claimsense.evals.harness import repository_for_case
from claimsense.observability.metrics import Metrics
from claimsense.pipeline import DecisionService
from claimsense.security.tokens import mint_user_token
from tests.conftest import ScriptedProvider


def make(cases, retriever, settings):
    metrics = Metrics("copilot-api")
    service = DecisionService(
        repository_for_case(cases["EC-001"]), ScriptedProvider(retriever), InMemoryAuditLog(), settings, metrics=metrics
    )
    return TestClient(create_app(service, settings, metrics=metrics)), service


def scrape(client, settings):
    return client.get("/metrics", headers={"Authorization": f"Bearer {settings.metrics_token}"})


def bearer(settings, user):
    return {"Authorization": f"Bearer {mint_user_token(user, 'ADJUSTER', ['CENTRAL'], settings)}"}


def test_metrics_require_the_scrape_token_and_refusals_are_audited(cases, retriever, settings):
    client, service = make(cases, retriever, settings)
    assert client.get("/metrics").status_code == 401
    user_token = bearer(settings, "ADJ-101")  # a user token is not a scrape token
    assert client.get("/metrics", headers=user_token).status_code == 401
    assert [r.resource for r in service.audit.records()] == ["GET /metrics", "GET /metrics"]
    assert scrape(client, settings).status_code == 200


def test_error_rate_volume_and_latency_are_exported(cases, retriever, settings):
    client, _ = make(cases, retriever, settings)
    client.post("/claims/CLM-1001/decision", headers=bearer(settings, "ADJ-101"))  # 200
    client.post("/claims/CLM-1001/decision", headers=bearer(settings, "ADJ-202"))  # 403
    client.post("/claims/CLM-1001/decision")  # 401
    text = scrape(client, settings).text
    route = 'route="/claims/{claim_id}/decision"'
    for status in ("200", "403", "401"):
        assert (
            f'claimsense_http_requests_total{{method="POST",{route},service="copilot-api",status="{status}"}} 1.0'
            in text
        )
    assert f'claimsense_http_request_duration_seconds_bucket{{le="0.5",{route},service="copilot-api"}}' in text
    assert 'claimsense_decisions_total{basis="model_verdict",outcome="APPROVE"} 1.0' in text


def test_labels_never_carry_claim_or_user_ids(cases, retriever, settings):
    client, _ = make(cases, retriever, settings)
    client.post("/claims/CLM-1001/decision", headers=bearer(settings, "ADJ-101"))
    text = scrape(client, settings).text
    assert "CLM-1001" not in text and "ADJ-101" not in text


def test_health_and_metrics_are_not_counted_as_traffic(cases, retriever, settings):
    client, _ = make(cases, retriever, settings)
    client.get("/healthz")
    scrape(client, settings)
    assert 'route="/healthz"' not in scrape(client, settings).text
