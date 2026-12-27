"""Capabilities shared by the runner and model adapters.

A selector may be used alone. A remote foreground client never needs the
background extraction capability.
"""

from typing import Protocol, runtime_checkable

from ..contracts import Action, ToolAction
from .schemas import Analysis, Answer, Reflection, TaskPlan


@runtime_checkable
class Selector(Protocol):
    ready: bool | None

    async def choose(self, data: dict) -> Answer | dict: ...


@runtime_checkable
class Planner(Protocol):
    ready: bool | None

    async def plan(self, data: dict) -> Action | dict: ...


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
