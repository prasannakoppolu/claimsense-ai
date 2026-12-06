"""The three judgment agents, defined on the OpenAI Agents SDK with strict typed outputs.

    Policy Coverage Agent      Is the loss covered by the policy wording? Searches the clause
                               corpus and cites the clause IDs it retrieved.
    Fraud & Consistency Agent  Do the documents tell the same story? Cites conflicting evidence;
                               drives referral to the Special Investigations Unit (SIU).
    Specialist Referral Agent  Does the claim need a specialist or more evidence first?
                               (injury, total loss, missing documents, ambiguous wording)

Agents are built per decision run, so the clause-search tool is bound to that run's
RetrievalLog and nothing is shared between runs or claims (ADR-002, ADR-005).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from agents import Agent, function_tool
from pydantic import BaseModel

from claimsense.contracts.decision import FraudConsistencyJudgment, PolicyCoverageJudgment, SpecialistReferralJudgment
from claimsense.retrieval import ClauseRetriever, RetrievalLog

PROMPTS_DIR = Path(__file__).parent / "prompts"


@cache
def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text()


@dataclass(frozen=True)
class AgentSpec:
    """One judgment dimension: its agent and the typed output it must return."""

    dimension: str
    agent: Agent
    output_type: type[BaseModel]


@dataclass(frozen=True)
class AgentSet:
    """The three agents of one decision run, keyed by what they judge."""

    policy_coverage: AgentSpec
    fraud_consistency: AgentSpec
    specialist_referral: AgentSpec

    def all(self) -> tuple[AgentSpec, ...]:
        return (self.policy_coverage, self.fraud_consistency, self.specialist_referral)


def build_search_tool(retriever: ClauseRetriever, log: RetrievalLog, top_k: int):
    """A clause-search tool bound to one run's retrieval log."""

    @function_tool
    def search_clauses(query: str) -> str:
        """Search the policy wording and return matching clauses with their clause IDs.

        Args:
            query: Plain-language description of what to look for, e.g. "collision damage cover"
                or "exclusion for unlisted drivers".
        """
        hits = retriever.search(query, top_k=top_k)
        log.add(query, hits)
        return json.dumps(
            [{"clause_id": h.clause_id, "title": h.title, "text": h.text} for h in hits]
            or [{"note": "no matching clauses"}]
        )

    return search_clauses


def build_agents(model_id: str, retriever: ClauseRetriever, log: RetrievalLog, top_k: int = 8) -> AgentSet:
    """Build a fresh agent set for one decision run."""
    policy_coverage_agent = Agent(
        name="Policy Coverage Agent",
        instructions=load_prompt("policy_coverage"),
        model=model_id,
        tools=[build_search_tool(retriever, log, top_k)],
        output_type=PolicyCoverageJudgment,
    )
    fraud_consistency_agent = Agent(
        name="Fraud & Consistency Agent",
        instructions=load_prompt("fraud_consistency"),
        model=model_id,
        output_type=FraudConsistencyJudgment,
    )
    specialist_referral_agent = Agent(
        name="Specialist Referral Agent",
        instructions=load_prompt("specialist_referral"),
        model=model_id,
        output_type=SpecialistReferralJudgment,
    )
    return AgentSet(
        policy_coverage=AgentSpec("policy_coverage", policy_coverage_agent, PolicyCoverageJudgment),
        fraud_consistency=AgentSpec("fraud_consistency", fraud_consistency_agent, FraudConsistencyJudgment),
        specialist_referral=AgentSpec("specialist_referral", specialist_referral_agent, SpecialistReferralJudgment),
    )
