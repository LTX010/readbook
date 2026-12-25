"""One bounded, stateless reading-agent run per request.

Policy selects read-only tools. All outputs are materialized from the authorized
prefix, never from a planner's free-form text.
"""

import asyncio
import logging
import re

import httpx

from .inference import Action, Answer
from .planning import Rejected, Session, Span, needs_planning, route, trace_relations
from .rules import ASK_SPEECH, SPEECH_MARKERS, label, literal_links
from .text import Prefix, Problem

LOG = logging.getLogger(__name__)
REQUEST_SECONDS = 12


class ReadingTools:
    """No open-file, SQL, arbitrary URL or progress-changing tool is exposed."""

    def __init__(self, prefix: Prefix, selection, get_links, calls=None):
        self.prefix = prefix
        self.sel = selection
        self.term = prefix.selection(selection)
        self.get_links = get_links
        self.calls = ["check_scope"] if calls is None else calls

    def focus(self, selection: Span):
        return ReadingTools(self.prefix, selection, self.get_links, self.calls)

    def mentions(self, before=None):
        self.calls.append("mentions")
        return self.prefix.mentions(self.sel, before)

    def search(self, question, limit=8, budget=2200):
        self.calls.append("search")
        cues = SPEECH_MARKERS if ASK_SPEECH.search(question) else ()
        return self.prefix.candidates(self.sel, question, limit, budget, cues)

    def relations(self, *, prioritize=True, predicate=None, incoming=None):
        self.calls.append("relations")
        spans = self.search("")
        positions = [a for a, b in spans] + [self.sel.start] if prioritize else []
        found = self.get_links(
            self.prefix.scope, self.term, positions, predicate=predicate, incoming=incoming
        )
        literal = [
            edge
            for edge in literal_links(self.prefix.text, spans, self.term)
            if (predicate is None or edge[1] == predicate)
            and (incoming is None or (edge[2] == self.term) == incoming)
        ]
        links = sorted(set(found + literal), key=lambda v: (-v[4], v[0], v[1], v[2]))
        return [
            {"subject": s, "predicate": p, "object": o, "start": a, "end": b}
            for s, p, o, a, b in links[:8]
            if 0 <= a < b <= self.prefix.scope.cursor
        ]

    def context(self, start, end, *, complete=False):
        self.calls.append("source")
        if complete:
            return next(
                ((a, b) for a, b in self.prefix.nearby(start) if a <= start and end <= b),
                None,
            )
        text = self.prefix.text
        return (
            max(start - 100, text.rfind("\n", 0, start) + 1),
            min(
                end + 100,
                len(text),
                text.find("\n", end) if "\n" in text[end : end + 100] else len(text),
            ),
        )

    def verify(self, spans):
        self.calls.append("verify")
        if len(spans) > 3 or any(not 0 <= a < b <= self.prefix.scope.cursor for a, b in spans):
            raise Problem()
        return [
            {
                "start": a,
                "end": b,
                "text": self.prefix.text[a:b],
                "kind": label(self.prefix.text[a:b]),
            }
            for a, b in sorted(set(spans))
        ]


class ReadingAgent:
    def __init__(self, store, model=None):
        self.store = store
        self.model = model

    def tools(self, key, revision, selection):
        return ReadingTools(self.store.visible(key, revision), selection, self.store.relations)

    async def run(self, key, revision, selection, question):
        if not question.strip() or len(question) > 200:
            raise Problem()
        tools = self.tools(key, revision, selection)
        intent = route(question)
        session = Session(tools, question)
        engine = "rules"
        fallback = None
        if self.model and self.model.ready and needs_planning(intent, question):
            try:
                # Queue wait, all decisions and final selection share one deadline.
                async with asyncio.timeout(REQUEST_SECONDS):
                    spans = await self.run_model(session)
                engine = "model"
            except Rejected as exc:
                fallback = str(exc)
            except (TimeoutError, httpx.TimeoutException):
                fallback = "timeout"
            except httpx.HTTPError:
                fallback = "unavailable"
            except (ValueError, KeyError, IndexError, TypeError):
                fallback = "invalid_response"
        if fallback:
            self.store.meta(key, revision)
            LOG.warning("Agent switched to local tools (%s)", fallback)
            tools.calls.append("fallback")
            # Never let a rejected plan influence the offline evidence pool.
            session = Session(tools, question)
        if engine == "rules":
            spans = self.run_local(session, intent)
        items = tools.verify(spans)
        self.store.meta(key, revision)
        status = "INSUFFICIENT" if not items else ("EVIDENCE" if engine == "model" else "RAW_ONLY")
        return dict(
            **tools.prefix.scope.fields(),
            intent=intent,
            engine=engine,
            status=status,
            items=items,
            tools=tools.calls,
            steps=session.trace(),
            fallback=fallback,
        )

    async def run_model(self, session):
        scope = session.tools.prefix.scope
        calls = session.tools.calls
        if hasattr(self.model, "plan"):
            while session.remaining:
                calls.append("plan")
                raw = await self.model.plan(session.payload())
                self.store.meta(scope.book_id, scope.revision)
                action = Action.model_validate(raw)
                if action.tool == "finish":
                    if action.source or action.term:
                        raise Rejected("invalid_action")
                    break
                session.execute(action)
        else:
            # Selection-only adapters can still operate on a single lookup.
            session.execute(Action(tool="search"), single=True)
        if not session.spans:
            return []
        calls.append("select")
        raw = await self.model.choose(session.payload())
        self.store.meta(scope.book_id, scope.revision)
        result = Answer.model_validate(raw)
        ids = [item.id for item in result.items]
        if (result.status == "EVIDENCE") != bool(ids):
            raise Rejected("invalid_selection")
        return session.select(ids)

    def run_local(self, session, intent):
        if intent == "abstain":
            return []
        if intent == "chain":
            return trace_relations(session)
        step = session.execute(Action(tool=intent), single=True, relation_question=session.question)
        if intent == "search":
            return self.rank(session.tools, session.spans.values(), session.question)
        return session.select(step["ids"][:3])

    @staticmethod
    def rank(tools, spans, question):
        text = tools.prefix.text
        words = {question[i : i + 2] for i in range(len(question) - 1)}
        writing = bool(re.search("谁写|作者|写信人|谁.*写的", question))

        def weight(span):
            a, b = span
            content = text[a:b]
            return (sum(s in content for s in words), tools.term in content, b)

        selected = []
        for a, b in sorted(spans, key=weight, reverse=True):
            if writing:
                if "写" not in text[a:b]:
                    continue
            elif tools.term not in text[a:b]:
                continue
            selected.append((a, b))
        return selected[:3]
