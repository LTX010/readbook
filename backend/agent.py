"""Stable entry point for HTTP handlers, scripts and direct Python users."""

from .reading_agent.contracts import QuestionRequest
from .reading_agent.guardrails.budget import REQUEST_SECONDS
from .reading_agent.guardrails.scope import ScopeGuard, open_prefix
from .reading_agent.llm.provider import AutonomousModel
from .reading_agent.runtime.orchestrator import run_question
from .reading_agent.tools.search import ReadingTools

__all__ = ["ReadingAgent"]


class ReadingAgent:
    """The V2 workflow is shared by all supported inference providers."""

    version = "v2"

    def __init__(self, store, model: AutonomousModel | None = None):
        self.store = store
        self.model = model

    def _tools(self, prefix, selection):
        facts = self.store.facts
        return ReadingTools(
            prefix,
            selection,
            facts.lookup_scoped,
            covered=facts.covered,
            events=self.store.events,
            indexed=self.store.events_ready,
            pipeline=self.store.pipeline,
        )

    def tools(self, key, revision, selection):
        return self._tools(self.store.visible(key, revision), selection)

    async def run(self, key, revision, selection, question):
        request = QuestionRequest(key, revision, selection, question)
        prefix = open_prefix(self.store, request)
        guard = ScopeGuard(prefix.scope, self.store.meta)
        tools = self._tools(prefix, selection)
        return await run_question(
            request,
            tools,
            guard,
            self.model,
            timeout=REQUEST_SECONDS,
        )
