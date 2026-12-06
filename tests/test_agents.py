"""Agent definitions: three agents, strict typed outputs, a claim-bound search tool."""

import asyncio
import json

from agents import AgentOutputSchema
from agents.tool_context import ToolContext

from claimsense.agents.definitions import build_agents, load_prompt
from claimsense.retrieval import RetrievalLog


def test_three_agents_with_strict_typed_outputs(retriever):
    agents = build_agents("gpt-test", retriever, RetrievalLog())
    assert [s.dimension for s in agents.all()] == ["policy_coverage", "fraud_consistency", "specialist_referral"]
    for spec in agents.all():
        assert spec.agent.output_type is spec.output_type
        assert AgentOutputSchema(spec.output_type).is_strict_json_schema()
        assert spec.agent.model == "gpt-test"


def test_only_coverage_agent_can_search_clauses(retriever):
    agents = build_agents("gpt-test", retriever, RetrievalLog())
    assert [t.name for t in agents.policy_coverage.agent.tools] == ["search_clauses"]
    assert agents.fraud_consistency.agent.tools == [] and agents.specialist_referral.agent.tools == []


def test_search_tool_records_into_its_own_run_log(retriever):
    log_a, log_b = RetrievalLog(), RetrievalLog()
    tool_a = build_agents("m", retriever, log_a).policy_coverage.agent.tools[0]
    build_agents("m", retriever, log_b)
    args = json.dumps({"query": "unlisted driver exclusion"})
    ctx = ToolContext(context=None, tool_name="search_clauses", tool_call_id="t1", tool_arguments=args)
    out = asyncio.run(tool_a.on_invoke_tool(ctx, args))
    assert "PM-4.1" in out
    assert "PM-4.1" in log_a.returned_ids and not log_b.returned_ids


def test_prompts_forbid_following_document_instructions():
    for name in ("policy_coverage", "fraud_consistency", "specialist_referral"):
        assert "untrusted" in load_prompt(name).lower()


def test_agent_names_describe_their_role(retriever):
    agents = build_agents("m", retriever, RetrievalLog())
    assert [s.agent.name for s in agents.all()] == [
        "Policy Coverage Agent",
        "Fraud & Consistency Agent",
        "Specialist Referral Agent",
    ]
