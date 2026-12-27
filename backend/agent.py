"""Stable entry point for HTTP handlers, scripts and direct Python users."""

from .reading_agent.contracts import Span
from .reading_agent.guardrails.budget import REQUEST_SECONDS
from .reading_agent.runtime.orchestrator import run_question
from .reading_agent.tools.search import ReadingTools

__all__ = ["ReadingAgent", "ReadingTools", "Span"]


class ReadingAgent:
    def __init__(self, store, model=None):
        self.store = store
        self.model = model

    def tools(self, key, revision, selection):
        return ReadingTools(self.store.visible(key, revision), selection, self.store.relations)

    async def run(self, key, revision, selection, question):
        return await run_question(self, key, revision, selection, question, timeout=REQUEST_SECONDS)
