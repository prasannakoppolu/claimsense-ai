"""Policy Coverage Agent: is the loss covered by the policy wording?

Searches the policy clause corpus with `search_clauses`, then decides COVERED,
NOT_COVERED (an exclusion or condition applies) or AMBIGUOUS. It may cite only
clause IDs that the search returned in this run; the verifier enforces that.
"""

from __future__ import annotations

import json
from typing import Any

from agents import function_tool

from claimsense.agents.base import JudgmentAgent
from claimsense.contracts.decision import PolicyCoverageJudgment
from claimsense.retrieval import ClauseRetriever, RetrievalLog


def build_search_tool(retriever: ClauseRetriever, log: RetrievalLog, top_k: int) -> Any:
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


class PolicyCoverageAgent(JudgmentAgent):
    display_name = "Policy Coverage Agent"
    dimension = "policy_coverage"
    prompt_name = "policy_coverage"
    output_type = PolicyCoverageJudgment

    def __init__(self, model_id: str, retriever: ClauseRetriever, retrieval_log: RetrievalLog, top_k: int = 8) -> None:
        # Set before super().__init__, which calls tools().
        self.retriever = retriever
        self.retrieval_log = retrieval_log
        self.top_k = top_k
        super().__init__(model_id)

    def tools(self) -> list[Any]:
        return [build_search_tool(self.retriever, self.retrieval_log, self.top_k)]
