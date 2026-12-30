"""Cognito sign-in (ADR-033): access tokens verified against the pool's keys, and the console's sign-in flow.

A local RSA key stands in for the user pool's signing key; its public half is served as the JWKS
that PyJWKClient fetches, so key lookup by `kid` runs exactly as it does against Cognito.
"""

import time
import uuid
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from claimsense.api.app import create_app
from claimsense.config import Settings
from claimsense.data.audit import InMemoryAuditLog
from claimsense.data.http_repository import HttpRepositoryProvider
from claimsense.data_access.app import create_data_access_app
from claimsense.demo_ui import DemoUiConfig, DemoUiRefused, check_safe_to_run, create_demo_ui_app
from claimsense.demo_ui.server import SESSION_COOKIE
from claimsense.evals.harness import repository_for_case
from claimsense.pipeline import DecisionService
from claimsense.security import tokens
from claimsense.security.tokens import AuthenticationError, mint_user_token, principal_from_user_token, scopes_of
from tests.conftest import ScriptedProvider

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TESTPOOL"
CLIENT_ID = "testclientid123"
KID = "test-key-1"
CLAIM = "CLM-1001"  # assigned to ADJ-101 in EC-001's fixtures

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def jwks(monkeypatch):
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(_KEY.public_key(), as_dict=True) | {
        "kid": KID,
        "use": "sig",
        "alg": "RS256",
    }
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [jwk]})
    tokens._jwks_clients.clear()
    yield
    tokens._jwks_clients.clear()


@pytest.fixture
def cognito_settings(settings) -> Settings:
    return replace(settings, auth_mode="cognito", cognito_issuer=ISSUER, cognito_client_id=CLIENT_ID)


def cognito_token(
    username="ADJ-101",
    groups=("role-ADJUSTER", "region-CENTRAL"),
    token_use="access",
    client_id=CLIENT_ID,
    issuer=ISSUER,
    expires_in=3600,
    key=_KEY,
    kid=KID,
) -> str:
    now = int(time.time())
    claims = {
        "sub": str(uuid.uuid4()),
        "cognito:groups": list(groups),
        "iss": issuer,
        "client_id": client_id,
        "token_use": token_use,
        "scope": "openid",
        "username": username,
        "iat": now,
        "exp": now + expires_in,
    }
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


# ------------------------------------------------------------------------ verification


def test_a_cognito_access_token_gives_user_role_and_regions(cognito_settings):
    p = principal_from_user_token(
        cognito_token(groups=("role-SUPERVISOR", "region-CENTRAL", "region-NORTH")), cognito_settings
    )
    assert (p.user_id, p.role, p.regions) == ("ADJ-101", "SUPERVISOR", frozenset({"CENTRAL", "NORTH"}))
    assert scopes_of(p.token, cognito_settings) == ["claims:read", "claims:decide", "audit:read"]


@pytest.mark.parametrize(
    ("token_kwargs", "why"),
    [
        ({"token_use": "id"}, "access token is required"),
        ({"client_id": "someone-else"}, "different app client"),
        ({"issuer": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_OTHER"}, "issuer"),
        ({"expires_in": -10}, "expired"),
        ({"key": _OTHER_KEY}, "Signature verification failed"),
        ({"kid": "unknown-key"}, "Unable to find a signing key"),
        ({"groups": ("region-CENTRAL",)}, "exactly one role group"),
        ({"groups": ("role-ADJUSTER", "role-SUPERVISOR")}, "exactly one role group"),
        ({"groups": ("role-ROOT",)}, "exactly one role group"),
    ],
)
def test_bad_cognito_tokens_are_refused(cognito_settings, token_kwargs, why):
    with pytest.raises(AuthenticationError, match=why):
        principal_from_user_token(cognito_token(**token_kwargs), cognito_settings)


def test_each_mode_accepts_only_its_own_tokens(settings, cognito_settings):
    dev = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], settings)
    with pytest.raises(AuthenticationError, match="not RS256"):
        principal_from_user_token(dev, cognito_settings)
    with pytest.raises(AuthenticationError):
        principal_from_user_token(cognito_token(), settings)


def test_cognito_mode_needs_its_issuer_and_client():
    with pytest.raises(ValueError, match="CLAIMSENSE_COGNITO_ISSUER"):
        Settings(auth_mode="cognito")
    with pytest.raises(ValueError, match="dev or cognito"):
        Settings(auth_mode="basic")


# --------------------------------------------------------------- end to end, cognito mode


@pytest.fixture
def stack(cases, retriever, cognito_settings):
    boundary_audit = InMemoryAuditLog(layer="data-access")
    boundary = create_data_access_app(
        store=repository_for_case(cases["EC-001"]).store, audit=boundary_audit, settings=cognito_settings
    )
    boundary_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=boundary), base_url="http://data-access")
    service = DecisionService(
        HttpRepositoryProvider(cognito_settings, client=boundary_http),
        ScriptedProvider(retriever),
        InMemoryAuditLog(layer="copilot-api"),
        cognito_settings,
    )
    api = create_app(service, cognito_settings)
    return api, boundary_http, boundary_audit


def test_two_user_test_with_cognito_tokens_at_both_layers(stack):
    api, _, boundary_audit = stack
    client = TestClient(api)
    ok = client.post(f"/claims/{CLAIM}/decision", headers={"Authorization": f"Bearer {cognito_token()}"})
    other = client.post(
        f"/claims/{CLAIM}/decision",
        headers={"Authorization": f"Bearer {cognito_token(username='ADJ-202')}", "X-Correlation-Id": "cg-2"},
    )
    assert ok.status_code == 200 and ok.json()["requested_by"] == "ADJ-101"
    assert other.status_code == 403 and set(other.json()) == {"code", "message", "correlation_id"}
    assert any(
        r.user_id == "ADJ-202" and r.result == "DENIED" for r in boundary_audit.records() if r.correlation_id == "cg-2"
    )
    dev = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], Settings())
    assert client.get("/claims", headers={"Authorization": f"Bearer {dev}"}).status_code == 401


# ------------------------------------------------------------------ the console's sign-in


@pytest.fixture
def console(stack, cognito_settings):
    api, boundary_http, _ = stack
    api_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://api")
    issued: dict = {}

    def cognito_endpoint(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/oauth2/token"
        form = parse_qs(request.content.decode())
        issued["form"] = form
        if form["code"] != ["good-code"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": issued["token"], "id_token": "x", "expires_in": 3600})

    config = DemoUiConfig(
        auth="cognito",
        cognito_domain="https://claimsense-test.auth.us-east-1.amazoncognito.com",
        cognito_client_id=CLIENT_ID,
        public_url="https://console.example.test",
    )
    app = create_demo_ui_app(
        cognito_settings,
        config,
        api_client=api_http,
        boundary_client=boundary_http,
        cognito_client=httpx.AsyncClient(
            transport=httpx.MockTransport(cognito_endpoint), base_url=config.cognito_domain
        ),
    )
    return TestClient(app, base_url="https://console.example.test", follow_redirects=False), issued


def sign_in(client, issued, token: str) -> httpx.Response:
    issued["token"] = token
    start = client.get("/ui/login")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    return client.get(f"/ui/callback?code=good-code&state={state}")


def test_login_sends_the_user_to_cognito_with_pkce(console):
    client, _ = console
    r = client.get("/ui/login")
    assert r.status_code == 302
    url = urlparse(r.headers["location"])
    q = parse_qs(url.query)
    assert url.netloc == "claimsense-test.auth.us-east-1.amazoncognito.com" and url.path == "/oauth2/authorize"
    assert q["response_type"] == ["code"] and q["client_id"] == [CLIENT_ID]
    assert q["redirect_uri"] == ["https://console.example.test/ui/callback"]
    assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) >= 43 and q["state"][0]


def test_sign_in_sets_an_httponly_session_and_the_console_uses_that_users_token(console):
    client, issued = console
    r = sign_in(client, issued, cognito_token())
    assert r.status_code == 302 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=") and "HttpOnly" in cookie and "Secure" in cookie
    assert "samesite=lax" in cookie.lower()
    assert "code_verifier" in issued["form"] and issued["form"]["redirect_uri"] == [
        "https://console.example.test/ui/callback"
    ]
    assert cognito_token()[:20] not in r.text  # the token never reaches the browser

    cfg = client.get("/ui/config").json()
    assert cfg["auth"] == "cognito" and cfg["session"]["user_id"] == "ADJ-101" and cfg["personas"] == []
    queue = client.get("/ui/api/claims", headers={"X-Demo-Persona": "session"})
    assert queue.status_code == 200 and [c["claim_id"] for c in queue.json()["items"]] == [CLAIM]
    # The persona header can't pick another user once real sign-in is on.
    assert client.get("/ui/api/claims", headers={"X-Demo-Persona": "SUP-900"}).json() == queue.json()
    # Sending no token still shows the 401.
    assert client.get("/ui/api/claims", headers={"X-Demo-Persona": "none"}).status_code == 401


def test_posts_need_the_console_header(console):
    client, issued = console
    sign_in(client, issued, cognito_token())
    bare = client.post(f"/ui/api/claims/{CLAIM}/decision", headers={"X-Demo-Persona": "session"})
    ok = client.post(
        f"/ui/api/claims/{CLAIM}/decision", headers={"X-Demo-Persona": "session", "X-ClaimSense-Console": "1"}
    )
    assert bare.status_code == 403 and ok.status_code == 200


def test_bad_sign_ins_are_refused(console):
    client, issued = console
    assert client.get("/ui/callback?code=good-code&state=made-up").status_code == 400
    issued["token"] = cognito_token()
    start = client.get("/ui/login")
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    assert client.get(f"/ui/callback?code=bad-code&state={state}").status_code == 400
    assert client.get(f"/ui/callback?code=good-code&state={state}").status_code == 400, "a state is single-use"
    no_role = sign_in(client, issued, cognito_token(groups=("region-CENTRAL",)))
    assert no_role.status_code == 403 and SESSION_COOKIE not in no_role.headers.get("set-cookie", "")


def test_logout_ends_the_session_and_signs_out_of_cognito(console):
    client, issued = console
    sign_in(client, issued, cognito_token())
    r = client.get("/ui/logout")
    assert r.status_code == 302 and r.headers["location"].startswith(
        "https://claimsense-test.auth.us-east-1.amazoncognito.com/logout?"
    )
    assert "logout_uri=https%3A%2F%2Fconsole.example.test%2F" in r.headers["location"]
    assert client.get("/ui/config").json()["session"] is None
    assert client.get("/ui/ops").status_code == 401


def test_cognito_console_mints_nothing_and_is_safe_to_run_anywhere(cognito_settings, settings):
    check_safe_to_run(replace(cognito_settings, jwt_secret="a-production-secret-0123456789abcdef"), {}, auth="cognito")
    with pytest.raises(DemoUiRefused, match="CLAIMSENSE_AUTH_MODE=cognito"):
        check_safe_to_run(settings, {}, auth="cognito")
    with pytest.raises(ValueError, match="CLAIMSENSE_UI_COGNITO_DOMAIN"):
        DemoUiConfig(auth="cognito")
