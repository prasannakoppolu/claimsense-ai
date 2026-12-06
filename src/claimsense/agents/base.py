"""Base class shared by the three judgment agents.

Each concrete agent declares what it judges (its name, prompt and typed output).
This base turns that into an OpenAI Agents SDK agent with a strict output schema,
and runs it with a timeout. Any failure becomes a labelled `JudgmentOutcome`,
never an exception, so the pipeline can fall back deterministically.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, ClassVar

from agents import Agent, Runner
from pydantic import BaseModel

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"


@cache
def load_prompt(name: str) -> str:
    """Instructions for an agent, kept as reviewable Markdown in agents/prompts/."""
    return (PROMPTS_DIR / f"{name}.md").read_text()


@dataclass(frozen=True)
class JudgmentOutcome:
    """Result of one agent run: a typed judgment, or the reason there is none."""

    dimension: str
    judgment: BaseModel | None
    error: str | None = None


class JudgmentAgent(ABC):
    """A model-judgment agent: one question, one strict typed answer.

    Subclasses set the class attributes below and may override `tools()`.
    """

    display_name: ClassVar[str]  # shown in traces, logs and reasoning summaries
    dimension: ClassVar[str]  # stable key used in API responses and composition
    prompt_name: ClassVar[str]  # file name in agents/prompts/, without .md
    output_type: ClassVar[type[BaseModel]]  # strict JSON schema the model must return

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        self.sdk_agent: Agent[Any] = Agent(
            name=self.display_name,
            instructions=load_prompt(self.prompt_name),
            model=model_id,
            tools=self.tools(),
            output_type=self.output_type,
        )

    def tools(self) -> list[Any]:
        """Tools this agent may call. None by default."""
        return []

    async def judge(self, claim_file: str, timeout_s: float) -> JudgmentOutcome:
        """Run the agent on a rendered claim file and return its typed judgment."""
        try:
            result = await asyncio.wait_for(Runner.run(self.sdk_agent, claim_file), timeout=timeout_s)
            judgment = result.final_output_as(self.output_type, raise_if_incorrect_type=True)
            return JudgmentOutcome(self.dimension, judgment)
        except TimeoutError:
            return JudgmentOutcome(self.dimension, None, f"timed out after {timeout_s:.0f}s")
        except Exception as exc:  # any model/SDK failure becomes a labelled fallback, never a crash
            logger.warning("%s failed: %s", self.display_name, exc, exc_info=True)
            return JudgmentOutcome(self.dimension, None, f"{type(exc).__name__}: {exc}"[:300])

    def __repr__(self) -> str:
        return f"{type(self).__name__}(model_id={self.model_id!r})"
