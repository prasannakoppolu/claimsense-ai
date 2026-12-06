"""The three agent classes: role-based names, strict typed outputs, a claim-bound search tool."""

import asyncio
import json

from agents import AgentOutputSchema
from agents.tool_context import ToolContext

from claimsense.agents import (
    FraudConsistencyAgent,
    JudgmentAgent,
    PolicyCoverageAgent,
    SpecialistReferralAgent,
    build_agent_set,
)
from claimsense.agents.base import load_prompt
from claimsense.contracts.decision import (
    FraudConsistencyJudgment,
    PolicyCoverageJudgment,
    SpecialistReferralJudgment,
)
from claimsense.retrieval import RetrievalLog


def test_agent_set_contains_one_instance_of_each_agent_class(retriever):
    agents = build_agent_set("gpt-test", retriever, RetrievalLog())
    assert [type(a) for a in agents.all()] == [PolicyCoverageAgent, FraudConsistencyAgent, SpecialistReferralAgent]
    assert all(isinstance(a, JudgmentAgent) for a in agents.all())


def test_agent_names_describe_their_role(retriever):
    agents = build_agent_set("m", retriever, RetrievalLog())
    assert [a.sdk_agent.name for a in agents.all()] == [
        "Policy Coverage Agent",
        "Fraud & Consistency Agent",
        "Specialist Referral Agent",
    ]


def test_each_agent_returns_its_own_strict_typed_output(retriever):
    expected = {
        PolicyCoverageAgent: PolicyCoverageJudgment,
        FraudConsistencyAgent: FraudConsistencyJudgment,
        SpecialistReferralAgent: SpecialistReferralJudgment,
    }
    for agent in build_agent_set("gpt-test", retriever, RetrievalLog()).all():
        assert agent.sdk_agent.output_type is expected[type(agent)]
        assert AgentOutputSchema(agent.output_type).is_strict_json_schema()
        assert agent.sdk_agent.model == "gpt-test"


def test_only_policy_coverage_agent_can_search_clauses(retriever):
    agents = build_agent_set("gpt-test", retriever, RetrievalLog())
    assert [t.name for t in agents.policy_coverage.sdk_agent.tools] == ["search_clauses"]
    assert agents.fraud_consistency.sdk_agent.tools == []
    assert agents.specialist_referral.sdk_agent.tools == []


def test_search_tool_records_into_its_own_run_log(retriever):
    log_a, log_b = RetrievalLog(), RetrievalLog()
    tool_a = PolicyCoverageAgent("m", retriever, log_a).sdk_agent.tools[0]
    PolicyCoverageAgent("m", retriever, log_b)
    args = json.dumps({"query": "unlisted driver exclusion"})
    ctx = ToolContext(context=None, tool_name="search_clauses", tool_call_id="t1", tool_arguments=args)
    out = asyncio.run(tool_a.on_invoke_tool(ctx, args))
    assert "PM-4.1" in out
    assert "PM-4.1" in log_a.returned_ids and not log_b.returned_ids


def test_prompts_forbid_following_document_instructions():
    for agent_class in (PolicyCoverageAgent, FraudConsistencyAgent, SpecialistReferralAgent):
        assert "untrusted" in load_prompt(agent_class.prompt_name).lower()
