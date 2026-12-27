"""Stable entry point for HTTP handlers, scripts and direct Python users."""

import os

from .reading_agent.contracts import QuestionRequest, Span
from .reading_agent.guardrails.budget import REQUEST_SECONDS
from .reading_agent.guardrails.scope import ScopeGuard, open_prefix
from .reading_agent.llm.provider import AutonomousModel, Planner, Selector
from .reading_agent.runtime.fallback import LOG
from .reading_agent.runtime.orchestrator import run_question
from .reading_agent.tools.search import ReadingTools

__all__ = ["LOG", "ReadingAgent", "ReadingTools", "Span"]


def configured_version(version=None):
    value = os.getenv("AGENT_VERSION", "legacy") if version is None else version
    if value not in ("legacy", "v2"):
        raise ValueError("AGENT_VERSION must be legacy or v2")
    return value


class ReadingAgent:
    def __init__(
        self, store, model: Selector | Planner | AutonomousModel | None = None, *, version=None
    ):
        configured = configured_version(version)
        # Selection-only and older planning adapters retain their existing protocol.
        capable = isinstance(model, AutonomousModel)
        self.version = configured if capable or model is None else "legacy"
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
            autonomous=self.version == "v2",
        )
