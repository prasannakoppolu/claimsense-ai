"""How judgments are obtained: run the agent set, in parallel, with a timeout each.

`JudgmentProvider` is the seam between deterministic code and model judgment. The
production provider runs the OpenAI Agents SDK. Tests substitute a provider that
returns fixed judgments, so pipeline logic is tested without network calls.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

from agents import Runner
from pydantic import BaseModel

from claimsense.agents.definitions import AgentSet, AgentSpec, build_agents
from claimsense.contracts.decision import FraudConsistencyJudgment, PolicyCoverageJudgment, SpecialistReferralJudgment
from claimsense.retrieval import ClauseRetriever, RetrievalLog

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class JudgmentOutcome:
    """Result of one agent: a typed judgment, or the reason there is none."""

    dimension: str
    judgment: BaseModel | None
    error: str | None = None


@dataclass(frozen=True)
class Judgments:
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
    """Runs the three agents concurrently on the OpenAI Agents SDK."""

    def __init__(self, model_id: str, retriever: ClauseRetriever, timeout_s: float, top_k: int) -> None:
        self._model_id = model_id
        self._retriever = retriever
        self._timeout_s = timeout_s
        self._top_k = top_k

    async def judge(self, claim_file: str) -> Judgments:
        log = RetrievalLog()
        agents: AgentSet = build_agents(self._model_id, self._retriever, log, self._top_k)
        policy_coverage, fraud_consistency, specialist_referral = await asyncio.gather(
            *(self._run_one(spec, claim_file) for spec in agents.all())
        )
        return Judgments(policy_coverage, fraud_consistency, specialist_referral, log)

    async def _run_one(self, spec: AgentSpec, claim_file: str) -> JudgmentOutcome:
        try:
            result = await asyncio.wait_for(Runner.run(spec.agent, claim_file), timeout=self._timeout_s)
            judgment = result.final_output_as(spec.output_type, raise_if_incorrect_type=True)
            return JudgmentOutcome(spec.dimension, judgment)
        except TimeoutError:
            return JudgmentOutcome(spec.dimension, None, f"timed out after {self._timeout_s:.0f}s")
        except Exception as exc:  # any model/SDK failure becomes a labelled fallback, never a crash
            logger.warning("agent %s failed: %s", spec.dimension, exc, exc_info=True)
            return JudgmentOutcome(spec.dimension, None, f"{type(exc).__name__}: {exc}"[:300])


__all__ = [
    "AgentsSdkProvider",
    "FraudConsistencyJudgment",
    "PolicyCoverageJudgment",
    "SpecialistReferralJudgment",
    "JudgmentOutcome",
    "JudgmentProvider",
    "Judgments",
]
