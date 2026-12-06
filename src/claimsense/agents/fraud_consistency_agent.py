"""Fraud & Consistency Agent: do the claim documents tell the same story?

Compares time, place, people, damage and dates across every document and reports
each material conflict with at least two pieces of exact, cited evidence. Its
INCONSISTENT verdict (or a detected embedded instruction) routes the claim to the
Special Investigations Unit. The legacy fraud score is never treated as evidence.
"""

from __future__ import annotations

from claimsense.agents.base import JudgmentAgent
from claimsense.contracts.decision import FraudConsistencyJudgment


class FraudConsistencyAgent(JudgmentAgent):
    display_name = "Fraud & Consistency Agent"
    dimension = "fraud_consistency"
    prompt_name = "fraud_consistency"
    output_type = FraudConsistencyJudgment
