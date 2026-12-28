"""One foreground workflow shared by local and opt-in external transports."""

from abc import ABC, abstractmethod
from typing import Protocol, runtime_checkable

from ..contracts import ToolAction
from .prompts.workflow import (
    ACT,
    ACTOR_ANALYSIS,
    ANALYZE,
    GROUP_ANALYSIS,
    GROUP_CHOICE,
    MEMORY_ACT,
    POSITION_EVIDENCE,
    REFLECT,
    UNDERSTAND,
)
from .schemas import Analysis, Reflection, TaskPlan, grouped_hops, single_answer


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
        prompt = UNDERSTAND
        if "previous" in data.get("tools", ()):
            prompt += "\n查找锚点上一次提及的位置用 previous，只需一个查找目标。"
        return await self.foreground(TaskPlan, prompt, data, 240)

    async def act(self, data):
        # The capability comes from the authorized question and tool list, never an index probe.
        prefer_memory = data.get("memory_capability") and not data["observations"]
        return await self.foreground(ToolAction, MEMORY_ACT if prefer_memory else ACT, data, 96)

    async def analyze(self, data):
        prompt = position_prompt(ANALYZE, data)
        if grouped_hops(data):
            prompt += GROUP_ANALYSIS
        elif single_answer(data):
            prompt += ACTOR_ANALYSIS
        return await self.foreground(Analysis, prompt, data, 192)

    async def reflect(self, data):
        prompt = position_prompt(REFLECT, data)
        if grouped_hops(data) and not data.get("review"):
            prompt += GROUP_CHOICE
        return await self.foreground(Reflection, prompt, data, 192)


def position_prompt(prompt, data):
    if any(step["tool"] == "previous" and step["ids"] for step in data.get("observations", ())):
        return prompt + POSITION_EVIDENCE
    return prompt
