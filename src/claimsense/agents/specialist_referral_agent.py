"""Specialist Referral Agent: does the claim need a specialist or more evidence first?

Flags reported injury, total loss, missing documents (for example a theft without
a crime reference number) and ambiguous wording. Any of these routes the claim to
ESCALATE so a specialist or senior adjuster handles it before a decision.
"""

from __future__ import annotations

from claimsense.agents.base import JudgmentAgent
from claimsense.contracts.decision import SpecialistReferralJudgment


class SpecialistReferralAgent(JudgmentAgent):
    display_name = "Specialist Referral Agent"
    dimension = "specialist_referral"
    prompt_name = "specialist_referral"
    output_type = SpecialistReferralJudgment
