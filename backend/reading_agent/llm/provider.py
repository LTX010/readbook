"""Capabilities shared by the runner and model adapters.

A selector may be used alone. A remote foreground client never needs the
background extraction capability.
"""

from typing import Protocol

from ..contracts import Action
from .schemas import Answer


class Selector(Protocol):
    ready: bool | None

    async def choose(self, data: dict) -> Answer | dict: ...


class Planner(Selector, Protocol):
    async def plan(self, data: dict) -> Action | dict: ...


class Extractor(Protocol):
    ready: bool | None
    front: int

    async def extract(self, text: str, start: int, end: int) -> list[tuple]: ...
