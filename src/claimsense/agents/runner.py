"""How judgments are obtained: run the three agents in parallel, each with a timeout.

`JudgmentProvider` is the seam between deterministic code and model judgment. The
production provider (`AgentsSdkProvider`) runs the real agents. Tests substitute a
provider that returns fixed judgments, so pipeline logic is tested without network calls.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from claimsense.agents.agent_set import build_agent_set
from claimsense.agents.base import JudgmentOutcome
from claimsense.retrieval import ClauseRetriever, RetrievalLog


@dataclass(frozen=True)
class Judgments:
    """What the three agents returned for one claim, plus that run's retrieval log."""

    policy_coverage: JudgmentOutcome
    fraud_consistency: JudgmentOutcome
    specialist_referral: JudgmentOutcome
    retrieval_log: RetrievalLog

    def failures(self) -> list[str]:
        return [
            f"{o.dimension}: {o.error}"
            for o in (self.policy_coverage, self.fraud_consistency, self.specialist_referral)
            if o.error
        ]


class JudgmentProvider(Protocol):
    async def judge(self, claim_file: str) -> Judgments: ...


class AgentsSdkProvider:
    """Runs the Policy Coverage, Fraud & Consistency and Specialist Referral agents concurrently."""

    def __init__(self, model_id: str, retriever: ClauseRetriever, timeout_s: float, top_k: int) -> None:
        self._model_id = model_id
        self._retriever = retriever
        self._timeout_s = timeout_s
        self._top_k = top_k

    async def judge(self, claim_file: str) -> Judgments:
        retrieval_log = RetrievalLog()
        agents = build_agent_set(self._model_id, self._retriever, retrieval_log, self._top_k)
        policy_coverage, fraud_consistency, specialist_referral = await asyncio.gather(
            *(agent.judge(claim_file, self._timeout_s) for agent in agents.all())
        )
        return Judgments(policy_coverage, fraud_consistency, specialist_referral, retrieval_log)


__all__ = ["AgentsSdkProvider", "JudgmentOutcome", "JudgmentProvider", "Judgments"]
