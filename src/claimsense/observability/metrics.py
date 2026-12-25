"""Prometheus metrics: error rate, call volume and latency for every service (ADR-026).

What is measured, per service:

    claimsense_http_requests_total{service, method, route, status}     call volume and error rate
    claimsense_http_request_duration_seconds{service, route}           p95 latency (histogram)
    claimsense_decisions_total{outcome, basis}                         co-pilot only
    claimsense_agent_failures_total{agent}                             co-pilot only

Labels use the ROUTE TEMPLATE (e.g. /claims/{claim_id}/decision), never the raw path, so
no claim ID, user ID or other record data ever reaches the metrics system.

/metrics is protected by a scrape token (machine credential) compared in constant time.
Successful scrapes are not written to the audit trail (every 5 s, no record data);
refused scrapes are, like any other refused call.
"""

from __future__ import annotations

import hmac
import time
from collections.abc import Callable
from typing import Any

from fastapi import Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

from claimsense.data.audit import AuditLog, Layer
from claimsense.security.tokens import AuthenticationError

# Seconds. Fine resolution around the 25 s / 60 s latency targets (SC-2) and the sub-second refusals.
LATENCY_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 15, 20, 25, 30, 45, 60, 90)
UNTRACKED_ROUTES = frozenset({"/metrics", "/healthz"})


class Metrics:
    """One registry per service instance, so services sharing a process (tests) stay separate."""

    def __init__(self, service: str) -> None:
        self.service = service
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "claimsense_http_requests",
            "HTTP requests handled",
            ["service", "method", "route", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "claimsense_http_request_duration_seconds",
            "HTTP request latency",
            ["service", "route"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.decisions = Counter(
            "claimsense_decisions", "First decisions produced", ["outcome", "basis"], registry=self.registry
        )
        self.agent_failures = Counter(
            "claimsense_agent_failures", "Agent runs that failed or timed out", ["agent"], registry=self.registry
        )

    def observe_request(self, method: str, route: str, status: int, seconds: float) -> None:
        self.requests.labels(self.service, method, route, str(status)).inc()
        self.latency.labels(self.service, route).observe(seconds)

    def observe_decision(self, outcome: str, basis: str, failed_agents: list[str]) -> None:
        self.decisions.labels(outcome, basis).inc()
        for agent in failed_agents:
            self.agent_failures.labels(agent).inc()


class MetricsMiddleware:
    """ASGI middleware recording volume, status and latency per route template."""

    def __init__(self, app: Any, metrics: Metrics) -> None:
        self._app = app
        self._metrics = metrics

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = time.perf_counter()
        status = {"code": 500}

        async def capture(message: dict) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        try:
            await self._app(scope, receive, capture)
        finally:
            route = getattr(scope.get("route"), "path", None) or _mount_path(scope) or "unmatched"
            if route not in UNTRACKED_ROUTES:
                self._metrics.observe_request(scope["method"], route, status["code"], time.perf_counter() - started)


def _mount_path(scope: dict) -> str | None:
    """Requests handled by a mounted sub-app (the MCP server) are grouped under its path."""
    path = scope.get("path", "")
    return "/mcp" if path.rstrip("/") == "/mcp" else None


def metrics_endpoint(metrics: Metrics, token: str, audit: AuditLog, layer: Layer) -> Callable:
    """A /metrics handler that requires `Authorization: Bearer <scrape token>`."""

    def scrape(request: Request) -> Response:
        auth = request.headers.get("authorization", "")
        presented = auth[7:] if auth.lower().startswith("bearer ") else ""
        if not token or not hmac.compare_digest(presented.encode(), token.encode()):
            audit.record(
                user_id="anonymous",
                action="AUTHENTICATE",
                resource="GET /metrics",
                result="DENIED",
                reason="invalid or missing metrics scrape token",
                correlation_id=request.headers.get("x-correlation-id", "metrics"),
                layer=layer,
            )
            raise AuthenticationError("invalid metrics scrape token")
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

    return scrape
