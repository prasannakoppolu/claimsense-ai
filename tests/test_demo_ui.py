"""Demo console (src/claimsense/demo_ui): it shows the real services' answers and adds no access of its own.

The console runs against the real co-pilot API and data access boundary apps, in process.
"""

import re
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from claimsense.api.app import create_app
from claimsense.config import Settings
from claimsense.data.audit import InMemoryAuditLog
from claimsense.data.http_repository import HttpRepositoryProvider
from claimsense.data_access.app import create_data_access_app
from claimsense.demo_ui import DemoUiConfig, DemoUiRefused, check_safe_to_run, create_demo_ui_app
from claimsense.demo_ui.server import DEV_JWT_SECRET, STATIC
from claimsense.evals.harness import repository_for_case
from claimsense.observability import Metrics
from claimsense.pipeline import DecisionService
from tests.conftest import ScriptedProvider

CLAIM = "CLM-1001"  # assigned to ADJ-101 in EC-001's fixtures


@pytest.fixture
def console(cases, retriever, settings):
    boundary_app = create_data_access_app(
        store=repository_for_case(cases["EC-001"]).store, audit=InMemoryAuditLog(layer="data-access"), settings=settings
    )
    boundary_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=boundary_app), base_url="http://data-access")
    provider = ScriptedProvider(retriever)
    metrics = Metrics("copilot-api")
    service = DecisionService(
        HttpRepositoryProvider(settings, client=boundary_http),
        provider,
        InMemoryAuditLog(layer="copilot-api"),
        settings,
        metrics=metrics,
    )
    api_app = create_app(service, settings, metrics)
    api_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=api_app), base_url="http://api")
    ui = create_demo_ui_app(settings, DemoUiConfig(), api_client=api_http, boundary_client=boundary_http)
    return TestClient(ui), provider


def as_(persona: str) -> dict[str, str]:
    return {"X-Demo-Persona": persona}


def test_page_and_assets_are_served(console):
    client, _ = console
    page = client.get("/")
    assert page.status_code == 200 and "ClaimSense AI" in page.text
    assert client.get("/ui/static/app.js").status_code == 200
    assert client.get("/ui/static/app.css").status_code == 200
    assert client.get("/ui/static/../server.py").status_code == 404
    assert client.get("/ui/static/server.py").status_code == 404


def test_config_lists_personas_and_no_secrets(console, settings):
    client, _ = console
    body = client.get("/ui/config")
    assert body.status_code == 200
    ids = [p["user_id"] for p in body.json()["personas"]]
    assert ids == ["ADJ-101", "ADJ-202", "ADJ-303", "SUP-900", "AUD-500"]
    for secret in (settings.jwt_secret, settings.service_jwt_secret, settings.metrics_token):
        assert secret not in body.text
    tour = body.json()["tour"]
    assert {"adjuster", "other_adjuster", "auditor", "rule_claims", "normal_claim"} <= set(tour)
    assert tour["normal_claim"]["persona"] == tour["adjuster"]


def test_queue_is_whatever_the_api_allows_for_the_persona(console):
    client, _ = console
    mine = client.get("/ui/api/claims", headers=as_("ADJ-101"))
    assert mine.status_code == 200
    assert [c["claim_id"] for c in mine.json()["items"]] == [CLAIM]
    assert client.get("/ui/api/claims", headers=as_("ADJ-202")).json()["items"] == []
    assert client.get("/ui/api/claims", headers=as_("AUD-500")).status_code == 403
    assert client.get("/ui/api/claims", headers=as_("none")).status_code == 401


def test_two_user_test_through_the_console(console):
    client, provider = console
    ok = client.post(f"/ui/api/claims/{CLAIM}/decision", headers=as_("ADJ-101"))
    assert ok.status_code == 200 and ok.json()["claim_id"] == CLAIM
    assert ok.headers["x-correlation-id"].startswith("ui-")

    refused = client.post(f"/ui/api/claims/{CLAIM}/decision", headers=as_("ADJ-202") | {"X-Correlation-Id": "ui-t2"})
    assert refused.status_code == 403
    assert refused.json() == {
        "code": "FORBIDDEN",
        "message": "not entitled to this resource",
        "correlation_id": "ui-t2",
    }
    assert provider.calls == 1, "no agent may run for the refused request"

    trace = client.get("/ui/api/audit?correlation_id=ui-t2", headers=as_("AUD-500"))
    assert trace.status_code == 200
    assert [(r["user_id"], r["result"]) for r in trace.json() if r["action"] == "GET_DECISION"] == [
        ("ADJ-202", "DENIED")
    ]
    assert client.get("/ui/api/audit", headers=as_("ADJ-101")).status_code == 403


def test_adjuster_confirmation_and_replay_through_the_console(console):
    client, _ = console
    d = client.post(f"/ui/api/claims/{CLAIM}/decision", headers=as_("ADJ-101")).json()
    key = str(uuid.uuid4())
    body = {"draft_id": d["draft_id"], "action": "CONFIRM", "final_outcome": d["outcome"]}
    first = client.post(
        f"/ui/api/claims/{CLAIM}/adjuster-decision", json=body, headers=as_("ADJ-101") | {"Idempotency-Key": key}
    )
    again = client.post(
        f"/ui/api/claims/{CLAIM}/adjuster-decision", json=body, headers=as_("ADJ-101") | {"Idempotency-Key": key}
    )
    assert first.status_code == 200 and first.json()["status"] == "CONFIRMED" and first.json()["replayed"] is False
    assert again.status_code == 200 and again.json()["replayed"] is True
    other = client.post(
        f"/ui/api/claims/{CLAIM}/adjuster-decision",
        json=body,
        headers=as_("SUP-900") | {"Idempotency-Key": str(uuid.uuid4())},
    )
    assert other.status_code == 403, "only the assigned adjuster confirms"


def test_claim_file_comes_from_the_boundary_under_the_personas_rbac(console):
    client, _ = console
    ok = client.get(f"/ui/claim-file/{CLAIM}", headers=as_("ADJ-101"))
    assert ok.status_code == 200
    assert ok.json()["claim"]["claim_id"] == CLAIM
    assert ok.json()["policy"]["policy_id"] == ok.json()["claim"]["policy_id"]
    assert ok.json()["documents"]
    for persona, status in (("ADJ-202", 403), ("AUD-500", 403), ("none", 401)):
        refused = client.get(f"/ui/claim-file/{CLAIM}", headers=as_(persona))
        assert refused.status_code == status
        assert set(refused.json()) <= {"code", "message", "correlation_id"}, "no claim data in a refusal"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/ui/api/metrics"),
        ("GET", "/ui/api/docs"),
        ("GET", "/ui/api/claims/CLM-1001/decision"),
        ("POST", "/ui/api/claims"),
        ("GET", "/ui/api/claims/../metrics"),
        ("POST", "/ui/api/claims/CLM-1001/decision/../../audit"),
        ("GET", "/ui/claim-file/not-a-claim"),
    ],
)
def test_console_forwards_only_the_routes_it_needs(console, method, path):
    client, _ = console
    assert client.request(method, path, headers=as_("SUP-900")).status_code == 404


def test_unknown_persona_is_refused(console):
    client, _ = console
    assert client.get("/ui/api/claims", headers=as_("ROOT")).status_code == 400


def test_ops_summary_counts_requests_and_decisions(console):
    client, _ = console
    client.post(f"/ui/api/claims/{CLAIM}/decision", headers=as_("ADJ-101"))
    client.post(f"/ui/api/claims/{CLAIM}/decision", headers=as_("ADJ-202"))
    ops = client.get("/ui/ops").json()
    assert ops["requests_by_status"].get("200", 0) >= 1 and ops["requests_by_status"].get("403", 0) >= 1
    assert ops["error_share"] == 0.0
    assert sum(ops["decisions"].values()) >= 1


def test_refuses_to_start_against_a_non_development_secret():
    with pytest.raises(DemoUiRefused):
        check_safe_to_run(Settings(jwt_secret="a-real-looking-production-secret-0123456789"), environ={})
    check_safe_to_run(Settings(jwt_secret=DEV_JWT_SECRET), environ={})
    check_safe_to_run(
        Settings(jwt_secret="a-real-looking-production-secret-0123456789"), environ={"CLAIMSENSE_DEMO_UI": "1"}
    )


def test_page_escapes_service_text():
    """Document text is untrusted: the script must escape it before inserting it into the page."""
    js = (STATIC / "app.js").read_text()
    assert "const esc =" in js
    # every innerHTML template that shows document text goes through esc() or highlight() (which escapes)
    assert "highlight(d.text" in js and re.search(
        r"function highlight\(text, excerpts\) \{\s+let html = esc\(text\);", js
    )
    assert "innerHTML = d.text" not in js and "${d.text}" not in js
    assert Path(STATIC / "index.html").read_text().count("<script") == 1


def test_console_on_the_client_sample_uses_its_tour_and_users(retriever, settings):
    from dataclasses import replace

    from claimsense.data.repository import load_local_repository

    client_dir = Path(__file__).resolve().parent.parent / "data" / "client_sample"
    settings = replace(settings, data_dir=client_dir)
    service = DecisionService(
        load_local_repository(client_dir), ScriptedProvider(retriever), InMemoryAuditLog(), settings
    )
    api_http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service, settings)), base_url="http://api"
    )
    client = TestClient(create_demo_ui_app(settings, DemoUiConfig(), api_client=api_http, boundary_client=api_http))
    cfg = client.get("/ui/config").json()
    assert cfg["dataset"] == "client_sample"
    assert [p["user_id"] for p in cfg["personas"]] == ["alice", "bob", "carol", "david", "eve", "frank", "grace"]
    assert cfg["tour"]["rule_claims"][0]["claim"] == "CLM-2024-2530"
    queue = client.get("/ui/api/claims", headers=as_("alice")).json()["items"]
    assert {c["assigned_adjuster"] for c in queue} == {"alice"} and len(queue) == 6
    d = client.post("/ui/api/claims/CLM-2024-2530/decision", headers=as_("david"))
    assert d.status_code == 200 and d.json()["outcome"] == "DENY"
    assert client.post("/ui/api/claims/CLM-2024-2530/decision", headers=as_("alice")).status_code == 403
