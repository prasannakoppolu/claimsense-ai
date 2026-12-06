"""The set of agents used for one decision run.

A fresh set is built per run, so the Policy Coverage Agent's search tool writes to
that run's RetrievalLog only and nothing is shared between runs or claims.
"""

from __future__ import annotations

from dataclasses import dataclass

from claimsense.agents.base import JudgmentAgent
from claimsense.agents.fraud_consistency_agent import FraudConsistencyAgent
from claimsense.agents.policy_coverage_agent import PolicyCoverageAgent
from claimsense.agents.specialist_referral_agent import SpecialistReferralAgent
from claimsense.retrieval import ClauseRetriever, RetrievalLog


@dataclass(frozen=True)
class AgentSet:
    policy_coverage: PolicyCoverageAgent
    fraud_consistency: FraudConsistencyAgent
    specialist_referral: SpecialistReferralAgent

    def all(self) -> tuple[JudgmentAgent, ...]:
        return (self.policy_coverage, self.fraud_consistency, self.specialist_referral)


def build_agent_set(model_id: str, retriever: ClauseRetriever, retrieval_log: RetrievalLog, top_k: int = 8) -> AgentSet:
    return AgentSet(
        policy_coverage=PolicyCoverageAgent(model_id, retriever, retrieval_log, top_k),
        fraud_consistency=FraudConsistencyAgent(model_id),
        specialist_referral=SpecialistReferralAgent(model_id),
    )
