"""Stable entry point for HTTP handlers, scripts and direct Python users."""

from .reading_agent.contracts import QuestionRequest, Span
from .reading_agent.guardrails.budget import REQUEST_SECONDS
from .reading_agent.guardrails.scope import ScopeGuard, open_prefix
from .reading_agent.llm.provider import Selector
from .reading_agent.runtime.fallback import LOG
from .reading_agent.runtime.orchestrator import run_question
from .reading_agent.tools.search import ReadingTools

__all__ = ["LOG", "ReadingAgent", "ReadingTools", "Span"]


class ReadingAgent:
    def __init__(self, store, model: Selector | None = None):
        self.store = store
        self.model = model

    def tools(self, key, revision, selection):
        return ReadingTools(self.store.visible(key, revision), selection, self.store.relations)

    async def run(self, key, revision, selection, question):
        request = QuestionRequest(key, revision, selection, question)
        prefix = open_prefix(self.store, request)
        guard = ScopeGuard(prefix.scope, self.store.meta)
        tools = ReadingTools(prefix, selection, self.store.relations)
        return await run_question(request, tools, guard, self.model, timeout=REQUEST_SECONDS)
