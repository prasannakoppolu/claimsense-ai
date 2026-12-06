"""Model-judgment zone: three agents on the OpenAI Agents SDK with strict typed outputs.

    PolicyCoverageAgent      policy_coverage_agent.py      Is the loss covered by the policy wording?
    FraudConsistencyAgent    fraud_consistency_agent.py    Do the documents tell the same story?
    SpecialistReferralAgent  specialist_referral_agent.py  Does the claim need a specialist first?

All three extend `JudgmentAgent` (base.py). Their instructions live in prompts/.
"""

from claimsense.agents.agent_set import AgentSet, build_agent_set
from claimsense.agents.base import JudgmentAgent, JudgmentOutcome
from claimsense.agents.fraud_consistency_agent import FraudConsistencyAgent
from claimsense.agents.policy_coverage_agent import PolicyCoverageAgent
from claimsense.agents.specialist_referral_agent import SpecialistReferralAgent

__all__ = [
    "AgentSet",
    "FraudConsistencyAgent",
    "JudgmentAgent",
    "JudgmentOutcome",
    "PolicyCoverageAgent",
    "SpecialistReferralAgent",
    "build_agent_set",
]
