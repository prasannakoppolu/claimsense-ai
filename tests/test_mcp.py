"""The MCP server on the data access boundary, exercised over real HTTP with the MCP client.

Same RBAC and audit as REST: a missing token is refused (and audited), an adjuster sees only
their own claim, an auditor sees no claim content, and every tool call leaves an audit record.
"""

import asyncio
import socket
import threading
import time
from dataclasses import replace

import httpx2
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from claimsense.data.audit import InMemoryAuditLog
from claimsense.data_access.app import create_data_access_app
from claimsense.evals.harness import repository_for_case
from claimsense.security.tokens import mint_user_token


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mcp_boundary(cases, settings):
    port = _free_port()
    cfg = replace(settings, mcp_public_url=f"http://127.0.0.1:{port}/mcp")
    audit = InMemoryAuditLog(layer="data-access")
    app = create_data_access_app(store=repository_for_case(cases["EC-001"]).store, audit=audit, settings=cfg)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp", cfg, audit
    server.should_exit = True
    thread.join(timeout=5)


async def _call(url: str, token: str, tool: str, args: dict | None = None):
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http,
        streamable_http_client(url, http_client=http) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        if tool == "__list__":
            return [t.name for t in (await session.list_tools()).tools]
        return await session.call_tool(tool, args or {})


def _text(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content)


def test_tools_are_read_only(mcp_boundary, settings):
    url, cfg, _ = mcp_boundary
    token = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], cfg)
    names = asyncio.run(_call(url, token, "__list__"))
    assert set(names) == {"list_my_claims", "get_claim", "get_claim_policy", "get_claim_documents"}


def test_request_without_token_is_401_and_audited(mcp_boundary):
    url, _, audit = mcp_boundary
    r = httpx2.post(
        url,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"accept": "application/json, text/event-stream"},
    )
    assert r.status_code == 401
    last = audit.records()[-1]
    assert (last.layer, last.action, last.result) == ("mcp", "AUTHENTICATE", "DENIED")


def test_assigned_adjuster_reads_own_claim(mcp_boundary):
    url, cfg, audit = mcp_boundary
    token = mint_user_token("ADJ-101", "ADJUSTER", ["CENTRAL"], cfg)
    result = asyncio.run(_call(url, token, "get_claim", {"claim_id": "CLM-1001"}))
    assert not result.is_error and "CLM-1001" in _text(result)
    last = audit.records()[-1]
    assert (last.layer, last.user_id, last.action, last.resource, last.result) == (
        "mcp",
        "ADJ-101",
        "READ_CLAIM",
        "CLM-1001",
        "GRANTED",
    )


@pytest.mark.parametrize("tool", ["get_claim", "get_claim_policy", "get_claim_documents"])
def test_other_adjuster_is_refused_with_no_claim_data(mcp_boundary, tool):
    url, cfg, audit = mcp_boundary
    token = mint_user_token("ADJ-202", "ADJUSTER", ["CENTRAL"], cfg)
    result = asyncio.run(_call(url, token, tool, {"claim_id": "CLM-1001"}))
    assert result.is_error and "FORBIDDEN" in _text(result)
    assert "Main St" not in _text(result) and "POL-50001" not in _text(result)
    last = audit.records()[-1]
    assert (last.user_id, last.resource, last.result) == ("ADJ-202", "CLM-1001", "DENIED")


def test_auditor_cannot_list_claims_over_mcp(mcp_boundary):
    url, cfg, _ = mcp_boundary
    token = mint_user_token("AUD-500", "AUDITOR", [], cfg)
    assert asyncio.run(_call(url, token, "list_my_claims")).is_error
