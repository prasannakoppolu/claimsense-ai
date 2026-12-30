"""Demo console: a browser UI over the RUNNING stack, for showing the team (`make ui`).

What it is
    A small, separate web app that serves one page (static/) and forwards its calls to the
    real co-pilot API and data access boundary. It adds no business logic: every outcome,
    citation, refusal and audit record you see comes from those services.

How sign-in works here (two modes, CLAIMSENSE_UI_AUTH)
    personas (local demos, the default)
        The presenter picks a persona from the dataset's users.json and the console mints a
        short-lived DEVELOPMENT user token for it, exactly as tests and scripts/demo.py do.
        The token never reaches the browser. So it must only run against a development stack:
          * it binds to 127.0.0.1 unless told otherwise,
          * it refuses to start unless the JWT secret is the development default or
            CLAIMSENSE_DEMO_UI=1 is set (compose sets it for the "demo" profile),
          * it is not part of the API image's command and has no route on the API itself.
    cognito (the deployed system, ADR-033)
        Real sign-in: /ui/login sends the user to the Cognito hosted sign-in page (OAuth 2.0
        authorization code with PKCE). /ui/callback exchanges the code server-side, verifies
        the access token like the services do, and keeps it in a server-side session; the
        browser holds only an HttpOnly, Secure, SameSite=Lax session cookie. The console mints
        nothing in this mode, and requests that change something must carry a custom header.

Routes (all under /ui so nothing collides with the services' own paths)
    GET  /                          the page
    GET  /ui/config                 personas, suggested claims for the tour, links
    GET  /ui/clauses                policy wording (not claim data) for showing citations
    *    /ui/api/<allowed route>    forwarded to the co-pilot API as the chosen persona
    GET  /ui/claim-file/<claim>     claim, policy and documents from the boundary, as the persona
    GET  /ui/ops                    a few counters from the API's /metrics (scrape token)

The persona arrives in the X-Demo-Persona header; "none" sends no token, to show a 401.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from claimsense.config import Settings
from claimsense.contracts.common import CLAIM_ID_PATTERN
from claimsense.security.tokens import (
    AuthenticationError,
    mint_service_token,
    mint_user_token,
    principal_from_user_token,
)

STATIC = Path(__file__).parent / "static"
DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-000"
NO_SIGN_IN = "none"
SESSION_COOKIE = "cs_session"
CONSOLE_HEADER = "x-claimsense-console"  # required on POSTs in cognito mode (a cross-site form can't set it)

# The only co-pilot API calls the page may make, as (method, path pattern). Anything else is
# refused here, so the console can't be used to reach /metrics or any future admin route.
_CLAIM = CLAIM_ID_PATTERN
ALLOWED_API_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GET", re.compile(r"claims")),
    ("POST", re.compile(rf"claims/{_CLAIM}/decision")),
    ("POST", re.compile(rf"claims/{_CLAIM}/adjuster-decision")),
    ("GET", re.compile(r"audit")),
)
FORWARDED_HEADERS = ("content-type", "idempotency-key", "x-correlation-id")

ROLE_NOTES = {
    "ADJUSTER": "Adjuster: sees and confirms only the claims assigned to them.",
    "SUPERVISOR": "Supervisor: reviews claims in their regions and reads the audit trail.",
    "AUDITOR": "Auditor: reads the audit trail only, never claim content.",
}


class DemoUiRefused(RuntimeError):
    """Raised at start-up when the console would mint tokens for a non-development stack."""


@dataclass(frozen=True)
class DemoUiConfig:
    api_url: str = "http://localhost:8000"
    data_access_url: str = "http://localhost:8001"
    grafana_url: str = "http://localhost:3000"
    prometheus_url: str = "http://localhost:9090"
    dashboard_url: str | None = None  # e.g. the CloudWatch dashboard on AWS; shown instead of Grafana
    auth: str = "personas"  # "personas" (local) or "cognito" (deployed)
    cognito_domain: str | None = None  # https://<prefix>.auth.<region>.amazoncognito.com
    cognito_client_id: str | None = None
    public_url: str | None = None  # where users reach the console, e.g. https://d123.cloudfront.net

    def __post_init__(self) -> None:
        if self.auth not in {"personas", "cognito"}:
            raise ValueError(f"CLAIMSENSE_UI_AUTH must be personas or cognito, got {self.auth!r}")
        if self.auth == "cognito" and not (self.cognito_domain and self.cognito_client_id and self.public_url):
            raise ValueError(
                "cognito sign-in needs CLAIMSENSE_UI_COGNITO_DOMAIN, CLAIMSENSE_UI_COGNITO_CLIENT_ID "
                "and CLAIMSENSE_UI_PUBLIC_URL"
            )

    @classmethod
    def from_env(cls) -> DemoUiConfig:
        return cls(
            api_url=os.environ.get("CLAIMSENSE_UI_API_URL", cls.api_url),
            data_access_url=os.environ.get("CLAIMSENSE_UI_DATA_ACCESS_URL", cls.data_access_url),
            grafana_url=os.environ.get("CLAIMSENSE_UI_GRAFANA_URL", cls.grafana_url),
            prometheus_url=os.environ.get("CLAIMSENSE_UI_PROMETHEUS_URL", cls.prometheus_url),
            dashboard_url=os.environ.get("CLAIMSENSE_UI_DASHBOARD_URL") or None,
            auth=os.environ.get("CLAIMSENSE_UI_AUTH", "personas"),
            cognito_domain=(os.environ.get("CLAIMSENSE_UI_COGNITO_DOMAIN") or "").rstrip("/") or None,
            cognito_client_id=os.environ.get("CLAIMSENSE_UI_COGNITO_CLIENT_ID") or None,
            public_url=(os.environ.get("CLAIMSENSE_UI_PUBLIC_URL") or "").rstrip("/") or None,
        )


def check_safe_to_run(settings: Settings, environ: dict[str, str] | None = None, auth: str = "personas") -> None:
    """Persona mode mints development tokens, so refuse anything that may be a real environment.
    Cognito mode mints nothing and is safe to run anywhere; it needs the services in cognito mode."""
    environ = os.environ if environ is None else environ
    if auth == "cognito":
        if settings.auth_mode != "cognito":
            raise DemoUiRefused("cognito sign-in needs CLAIMSENSE_AUTH_MODE=cognito to verify the tokens it gets")
        return
    if settings.jwt_secret != DEV_JWT_SECRET and environ.get("CLAIMSENSE_DEMO_UI") != "1":
        raise DemoUiRefused(
            "The demo console mints development user tokens. CLAIMSENSE_JWT_SECRET is not the development "
            "default, so this may be a real environment. Set CLAIMSENSE_DEMO_UI=1 only for a demo stack."
        )


def _load_users(settings: Settings) -> dict[str, dict[str, Any]]:
    users = json.loads((settings.data_dir / "users.json").read_text())
    return {u["user_id"]: u for u in users}


def _tour(settings: Settings) -> dict[str, Any]:
    """The guided tour: data/<dataset>/demo_tour.json if the dataset has one, else picked from the
    generated dataset the same way scripts/demo.py picks its claims."""
    custom = settings.data_dir / "demo_tour.json"
    if custom.exists():
        return json.loads(custom.read_text())
    picks = _tour_claims(settings)
    return {
        "adjuster": "ADJ-101",
        "other_adjuster": "ADJ-202",
        "auditor": "AUD-500",
        "rule_claims": [
            {
                "claim": picks["lapsed"],
                "persona": "ADJ-101",
                "title": "A lapsed policy",
                "sub": "Decided by a code rule; no model call",
            }
        ]
        if picks["lapsed"]
        else [],
        "normal_claim": {"claim": picks["normal"], "persona": "ADJ-101"},
    }


def _tour_claims(settings: Settings) -> dict[str, str | None]:
    """Claims the guided tour uses on the generated dataset, picked the same way scripts/demo.py picks them."""
    path = settings.data_dir / "claims.jsonl"
    if not path.exists():
        return {"lapsed": None, "normal": None, "conflict": None}
    claims = [json.loads(line) for line in path.read_text().splitlines() if line]
    manifest_path = settings.data_dir / "manifest.jsonl"
    scenario = {}
    if manifest_path.exists():
        for line in manifest_path.read_text().splitlines():
            if line:
                row = json.loads(line)
                scenario[row["claim_id"]] = row["scenario"]
    mine = [c for c in claims if c["assigned_adjuster"] == "ADJ-101"]

    def first(pred) -> str | None:
        return next((c["claim_id"] for c in mine if pred(c)), None)

    return {
        "lapsed": first(lambda c: scenario.get(c["claim_id"]) == "lapsed_policy"),
        "normal": first(lambda c: scenario.get(c["claim_id"]) == "clean_collision" and not c["injury_reported"]),
        "conflict": first(lambda c: scenario.get(c["claim_id"]) == "timeline_conflict"),
    }


def _ops_summary(text: str) -> dict[str, Any]:
    """Totals from Prometheus text format: requests by status class, decisions by outcome and basis."""
    by_status: dict[str, float] = {}
    decisions: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("claimsense_http_requests_total{"):
            code = line.split('status="')[1].split('"')[0]
            by_status[code] = by_status.get(code, 0) + float(line.rsplit(" ", 1)[1])
        elif line.startswith("claimsense_decisions_total{"):
            outcome = line.split('outcome="')[1].split('"')[0]
            basis = line.split('basis="')[1].split('"')[0]
            key = f"{outcome}|{basis}"
            decisions[key] = decisions.get(key, 0) + float(line.rsplit(" ", 1)[1])
    total = sum(by_status.values())
    errors = sum(v for k, v in by_status.items() if k.startswith("5"))
    return {
        "requests_by_status": dict(sorted(by_status.items())),
        "requests_total": total,
        "error_share": (errors / total) if total else 0.0,
        "decisions": decisions,
    }


@dataclass
class Session:
    access_token: str
    user_id: str
    role: str
    regions: list[str]
    expires_at: float


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def create_demo_ui_app(
    settings: Settings | None = None,
    config: DemoUiConfig | None = None,
    api_client: httpx.AsyncClient | None = None,
    boundary_client: httpx.AsyncClient | None = None,
    cognito_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    config = config or DemoUiConfig.from_env()
    cognito = config.auth == "cognito"
    users = {} if cognito else _load_users(settings)
    tour = _tour(settings)
    clauses = json.loads(settings.clause_corpus_path.read_text())
    api = api_client or httpx.AsyncClient(base_url=config.api_url, timeout=120)
    boundary = boundary_client or httpx.AsyncClient(base_url=config.data_access_url, timeout=30)
    idp = cognito_client or httpx.AsyncClient(base_url=config.cognito_domain or "http://unused", timeout=10)
    sessions: dict[str, Session] = {}
    pending_logins: dict[str, tuple[str, float]] = {}  # state -> (PKCE verifier, expiry)

    app = FastAPI(title="ClaimSense demo console", docs_url=None, redoc_url=None, openapi_url=None)

    def current_session(request: Request) -> Session | None:
        sid = request.cookies.get(SESSION_COOKIE)
        session = sessions.get(sid) if sid else None
        if session and session.expires_at <= time.time():
            sessions.pop(sid, None)
            return None
        return session

    def user_token(persona: str | None, request: Request) -> str | None:
        if persona in (None, "", NO_SIGN_IN):
            return None  # "send no token", to show the 401, in either mode
        if cognito:  # the signed-in user's own token; the persona header can't choose anyone else
            if request.method == "POST" and request.headers.get(CONSOLE_HEADER) != "1":
                raise HTTPException(403, "missing console header")
            session = current_session(request)
            return session.access_token if session else None
        user = users.get(persona)
        if user is None:
            raise HTTPException(400, f"unknown persona {persona!r}")
        return mint_user_token(user["user_id"], user["role"], user["regions"], settings, ttl_minutes=5)

    def timed(resp: httpx.Response, started: float, correlation_id: str) -> Response:
        headers = {
            "x-correlation-id": correlation_id,
            "x-upstream-ms": str(round((time.perf_counter() - started) * 1000)),
        }
        media = resp.headers.get("content-type", "application/json")
        return Response(content=resp.content, status_code=resp.status_code, media_type=media, headers=headers)

    def upstream_down(exc: Exception, what: str) -> JSONResponse:
        return JSONResponse(
            status_code=502,
            content={"code": "DEMO_UPSTREAM_UNREACHABLE", "message": f"{what} not reachable: {type(exc).__name__}"},
        )

    # ------------------------------------------------------------------ page

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/ui/static/{name}", include_in_schema=False)
    def static(name: str) -> FileResponse:
        if name not in {"app.js", "app.css"}:
            raise HTTPException(404)
        return FileResponse(STATIC / name, headers={"Cache-Control": "no-store"})

    @app.get("/ui/config")
    def ui_config(request: Request) -> dict[str, Any]:
        personas = [
            {
                "user_id": u["user_id"],
                "role": u["role"],
                "regions": u["regions"],
                "note": ROLE_NOTES.get(u["role"], ""),
            }
            for u in users.values()
        ]
        session = current_session(request) if cognito else None
        return {
            "auth": config.auth,
            "session": (
                {"user_id": session.user_id, "role": session.role, "regions": session.regions} if session else None
            ),
            "personas": personas,
            "tour": tour,
            "links": {
                "grafana": config.grafana_url,
                "prometheus": config.prometheus_url,
                "dashboard": config.dashboard_url,
            },
            "model_id": settings.model_id,
            "dataset": settings.data_dir.name,
        }

    @app.get("/ui/clauses")
    def ui_clauses() -> dict[str, Any]:
        return {"wording_version": clauses.get("wording_version"), "clauses": clauses["clauses"]}

    # ------------------------------------------------------------- co-pilot API

    @app.api_route("/ui/api/{path:path}", methods=["GET", "POST"])
    async def forward(
        path: str,
        request: Request,
        x_demo_persona: Annotated[str | None, Header()] = None,
    ) -> Response:
        if not any(request.method == m and p.fullmatch(path) for m, p in ALLOWED_API_ROUTES):
            raise HTTPException(404, "not a route the demo console forwards")
        token = user_token(x_demo_persona, request)
        correlation_id = request.headers.get("x-correlation-id") or f"ui-{uuid4().hex[:12]}"
        headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARDED_HEADERS}
        headers["X-Correlation-Id"] = correlation_id
        if token:
            headers["Authorization"] = f"Bearer {token}"
        started = time.perf_counter()
        try:
            resp = await api.request(
                request.method,
                f"/{path}",
                params=dict(request.query_params),
                headers=headers,
                content=await request.body() if request.method == "POST" else None,
            )
        except httpx.TransportError as exc:
            return upstream_down(exc, "co-pilot API")
        return timed(resp, started, correlation_id)

    # ---------------------------------------------------- claim file (boundary)

    @app.get("/ui/claim-file/{claim_id}")
    async def claim_file(
        claim_id: str,
        request: Request,
        x_demo_persona: Annotated[str | None, Header()] = None,
        x_correlation_id: Annotated[str | None, Header()] = None,
    ) -> Response:
        """What the adjuster would see in CMS, PAS and DMS, read through the boundary under their RBAC."""
        if not re.fullmatch(_CLAIM, claim_id):
            raise HTTPException(404)
        token = user_token(x_demo_persona, request)
        correlation_id = x_correlation_id or f"ui-{uuid4().hex[:12]}"
        headers = {"Authorization": f"Bearer {mint_service_token(settings)}", "X-Correlation-Id": correlation_id}
        if token:
            headers["X-User-Token"] = token
        started = time.perf_counter()
        try:
            claim = await boundary.get(f"/cms/claims/{claim_id}", headers=headers)
            if claim.status_code != 200:
                return timed(claim, started, correlation_id)
            policy = await boundary.get(f"/pas/policies/{claim.json()['policy_id']}", headers=headers)
            docs = await boundary.get(f"/dms/claims/{claim_id}/documents", headers=headers)
        except httpx.TransportError as exc:
            return upstream_down(exc, "data access boundary")
        for part in (policy, docs):
            if part.status_code != 200:
                return timed(part, started, correlation_id)
        body = {"claim": claim.json(), "policy": policy.json(), "documents": docs.json()["items"]}
        return JSONResponse(
            body,
            headers={
                "x-correlation-id": correlation_id,
                "x-upstream-ms": str(round((time.perf_counter() - started) * 1000)),
            },
        )

    # ------------------------------------------------------------------ ops

    @app.get("/ui/ops")
    async def ops(request: Request) -> Response:
        if cognito and current_session(request) is None:
            return JSONResponse(status_code=401, content={"code": "SIGN_IN_REQUIRED", "message": "sign in first"})
        try:
            resp = await api.get("/metrics", headers={"Authorization": f"Bearer {settings.metrics_token}"})
        except httpx.TransportError as exc:
            return upstream_down(exc, "co-pilot API")
        if resp.status_code != 200:
            return JSONResponse(
                status_code=502, content={"code": "DEMO_METRICS", "message": f"HTTP {resp.status_code}"}
            )
        return JSONResponse(_ops_summary(resp.text))

    # ----------------------------------------------------- cognito sign-in

    @app.get("/ui/login", include_in_schema=False)
    def login() -> Response:
        if not cognito:
            raise HTTPException(404)
        now = time.time()
        for st, (_, exp) in list(pending_logins.items()):
            if exp <= now:
                pending_logins.pop(st, None)
        state = secrets.token_urlsafe(24)
        verifier, challenge = _pkce_pair()
        pending_logins[state] = (verifier, now + 600)
        query = httpx.QueryParams(
            response_type="code",
            client_id=config.cognito_client_id,
            redirect_uri=f"{config.public_url}/ui/callback",
            scope="openid",
            state=state,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
        return RedirectResponse(f"{config.cognito_domain}/oauth2/authorize?{query}", status_code=302)

    @app.get("/ui/callback", include_in_schema=False)
    async def callback(code: str | None = None, state: str | None = None) -> Response:
        if not cognito:
            raise HTTPException(404)
        entry = pending_logins.pop(state or "", None)
        if not code or entry is None or entry[1] <= time.time():
            raise HTTPException(400, "sign-in expired or not started here; start again from the console")
        try:
            resp = await idp.post(
                "/oauth2/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": config.cognito_client_id,
                    "code": code,
                    "redirect_uri": f"{config.public_url}/ui/callback",
                    "code_verifier": entry[0],
                },
            )
        except httpx.TransportError as exc:
            return upstream_down(exc, "Cognito")
        if resp.status_code != 200:
            raise HTTPException(400, "Cognito refused the sign-in code")
        tokens = resp.json()
        try:
            principal = principal_from_user_token(tokens["access_token"], settings)  # same check as the services
        except (AuthenticationError, KeyError) as exc:
            raise HTTPException(403, f"signed in, but not allowed to use ClaimSense: {exc}") from exc
        sid = secrets.token_urlsafe(32)
        sessions[sid] = Session(
            access_token=tokens["access_token"],
            user_id=principal.user_id,
            role=principal.role,
            regions=sorted(principal.regions),
            expires_at=time.time() + int(tokens.get("expires_in", 3600)) - 30,
        )
        out = RedirectResponse("/", status_code=302)
        out.set_cookie(
            SESSION_COOKIE,
            sid,
            httponly=True,
            secure=str(config.public_url).startswith("https://"),
            samesite="lax",
            max_age=int(tokens.get("expires_in", 3600)),
            path="/",
        )
        return out

    @app.get("/ui/logout", include_in_schema=False)
    def logout(request: Request) -> Response:
        if not cognito:
            raise HTTPException(404)
        sessions.pop(request.cookies.get(SESSION_COOKIE, ""), None)
        query = httpx.QueryParams(client_id=config.cognito_client_id, logout_uri=f"{config.public_url}/")
        out = RedirectResponse(f"{config.cognito_domain}/logout?{query}", status_code=302)
        out.delete_cookie(SESSION_COOKIE, path="/")
        return out

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}  # the console itself; /ui/health reports the services behind it

    @app.get("/ui/health")
    async def health() -> dict[str, bool]:
        async def up(client: httpx.AsyncClient) -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.TransportError:
                return False

        return {"api": await up(api), "data_access": await up(boundary)}

    return app
