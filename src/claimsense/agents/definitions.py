"""The three judgment agents, defined on the OpenAI Agents SDK with strict typed outputs.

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

from claimsense.contracts.decision import ConsistencyJudgment, CoverageJudgment, ExposureJudgment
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
    coverage: AgentSpec
    consistency: AgentSpec
    exposure: AgentSpec

    def all(self) -> tuple[AgentSpec, ...]:
        return (self.coverage, self.consistency, self.exposure)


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
    coverage = Agent(
        name="coverage-analyst",
        instructions=load_prompt("coverage"),
        model=model_id,
        tools=[build_search_tool(retriever, log, top_k)],
        output_type=CoverageJudgment,
    )
    consistency = Agent(
        name="consistency-analyst",
        instructions=load_prompt("consistency"),
        model=model_id,
        output_type=ConsistencyJudgment,
    )
    exposure = Agent(
        name="exposure-analyst",
        instructions=load_prompt("exposure"),
        model=model_id,
        output_type=ExposureJudgment,
    )
    return AgentSet(
        coverage=AgentSpec("coverage", coverage, CoverageJudgment),
        consistency=AgentSpec("consistency", consistency, ConsistencyJudgment),
        exposure=AgentSpec("exposure", exposure, ExposureJudgment),
    )
