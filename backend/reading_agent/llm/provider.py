"""One foreground workflow shared by local and opt-in external transports."""

from abc import ABC, abstractmethod
from typing import Protocol, runtime_checkable

from ..contracts import ToolAction
from .prompts.workflow import (
    ACT,
    ANALYZE,
    PLAN_FEEDBACK,
    POSITION_EVIDENCE,
    REFLECT,
    REPAIR_ANALYSIS,
    REPLAN_FEEDBACK,
    REVISE_PLAN,
    UNDERSTAND,
)
from .schemas import Analysis, Reflection, TaskPlan


class Extractor(Protocol):
    ready: bool | None
    front: int

    async def extract(self, text: str, start: int, end: int) -> list[tuple]: ...


@runtime_checkable
class AutonomousModel(Protocol):
    """Model operations for a scoped, multi-stage reading request."""

    ready: bool | None

    async def understand(self, data: dict) -> TaskPlan | dict: ...

    async def act(self, data: dict) -> ToolAction | dict: ...

    async def analyze(self, data: dict) -> Analysis | dict: ...

    async def reflect(self, data: dict) -> Reflection | dict: ...


class WorkflowModel(ABC):
    """The transport owns credentials and admission, the stages share one set of prompts."""

    @abstractmethod
    async def foreground(self, schema, prompt, data, tokens): ...

    async def understand(self, data):
        prompt = REVISE_PLAN if "previous_plan" in data else UNDERSTAND
        return await self.foreground(TaskPlan, prompt, data, 240)

    async def act(self, data):
        return await self.foreground(ToolAction, ACT, data, 96)

    async def analyze(self, data):
        prompt = position_prompt(ANALYZE, data)
        if "analysis_feedback" in data:
            prompt += REPAIR_ANALYSIS
        return await self.foreground(Analysis, prompt, data, 192)

    async def reflect(self, data):
        prompt = position_prompt(REFLECT, data)
        if data.get("can_revise_plan"):
            prompt += PLAN_FEEDBACK
        if (data["can_replan"] or data.get("can_revise_plan")) and data.get("request_gap", True):
            prompt += REPLAN_FEEDBACK
        return await self.foreground(Reflection, prompt, data, 192)


def position_prompt(prompt, data):
    if any(
        step["tool"] in {"first", "previous"} and step["ids"]
        for step in data.get("observations", ())
    ):
        return prompt + POSITION_EVIDENCE
    return prompt
