"""Contract for a future, explicitly requested local illustration.

This module is outside the agent tool registry. There is no renderer, HTTP
endpoint, image cache or background generation in the current application.
"""

from dataclasses import dataclass
from typing import Protocol

from .reading_agent.contracts import EvidenceSpan
from .text import Prefix, Problem, Snapshot


@dataclass(frozen=True)
class PortraitSource:
    scope: Snapshot
    person: EvidenceSpan
    descriptions: tuple[EvidenceSpan, ...]
    max_input_end: int

    def excerpts(self, prefix: Prefix) -> tuple[str, ...]:
        """Re-read approved description spans after the caller refreshes scope."""
        if prefix.scope != self.scope:
            raise Problem("SCOPE_CHANGED", 409)
        if not self.descriptions or not 0 < self.max_input_end <= self.scope.cursor:
            raise Problem()
        for a, b in (self.person, *self.descriptions):
            if not 0 <= a < b <= self.max_input_end:
                raise Problem()
        return tuple(prefix.text[a:b] for a, b in self.descriptions)


class PortraitProvider(Protocol):
    async def render(self, descriptions: tuple[str, ...]) -> bytes: ...
