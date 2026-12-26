"""One bounded, stateless reading-agent run per request.

Policy selects read-only tools. All outputs are materialized from the authorized
prefix, never from a planner's free-form text.
"""

import asyncio
import logging
from dataclasses import replace

import httpx

from .bm25 import BM25Index
from .comparison import comparison, lookup_comparison
from .evidence import needs_explanation, plot_candidates, select_evidence
from .inference import Action, Answer, ProfileSelection
from .planning import (
    Rejected,
    Session,
    Span,
    chain_evidence,
    direct_tools,
    matches_transfer,
    needs_planning,
    relation_evidence,
    route,
    trace_relations,
    transferred,
    unbound_evidence,
)
from .profile import ProfileSession, ProfileTask
from .rules import ASK_SPEECH, SPEECH_MARKERS, label, literal_links
from .text import Prefix, Problem

LOG = logging.getLogger(__name__)
REQUEST_SECONDS = 12


class ReadingTools:
    """No open-file, SQL, arbitrary URL or progress-changing tool is exposed."""

    def __init__(self, prefix: Prefix, selection, get_links, calls=None):
        self.prefix = prefix
        self.sel = selection
        self.term = prefix.selection(selection) if selection is not None else ""
        self.get_links = get_links
        self.calls = ["check_scope"] if calls is None else calls

    def focus(self, selection: Span):
        return ReadingTools(self.prefix, selection, self.get_links, self.calls)

    def mentions(self, before=None):
        self.calls.append("mentions")
        return self.prefix.mentions(self.sel, before)

    def search(self, question, limit=8, budget=2200):
        self.calls.append("search")
        if self.sel is None:
            return plot_candidates(self.prefix, question, limit, budget)
        cues = SPEECH_MARKERS if ASK_SPEECH.search(question) else ()
        return self.prefix.candidates(self.sel, question, limit, budget, cues)

    def relations(self, *, prioritize=True, predicate=None, incoming=None, question=""):
        self.calls.append("relations")
        spans = self.search("")
        if question and predicate:
            # Middle chapters may be outside the first/last mention window.
            spans = sorted(set(spans + self.search(question)))
            # A frequent speaker may crowd a rare handoff out of both windows.
            # Probe only the first and last visible occurrence of the named item.
            item = transferred(question) if predicate == "GIVE" else None
            text = self.prefix.text
            if (
                item
                and item not in {"它", "他", "她"}
                and not any(item in text[a:b] and self.term in text[a:b] for a, b in spans)
            ):
                for pos in {text.find(item), text.rfind(item)}:
                    if pos >= 0:
                        spans.extend(
                            (a, b)
                            for a, b in self.prefix.nearby(pos)
                            if a <= pos < b and self.term in text[a:b]
                        )
                spans = sorted(set(spans))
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
        if predicate == "GIVE":
            links = [
                link
                for link in links
                if matches_transfer(question, self.prefix.text[link[3] : link[4]], link[0], link[2])
            ]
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
                "line": self.prefix.line_at(a),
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

    async def run(self, key, revision, selection, question: str | ProfileTask):
        if isinstance(question, ProfileTask):
            if selection is None:
                raise Problem()
            return await self.run_profile(self.tools(key, revision, selection), question)
        if not question.strip() or len(question) > 200:
            raise Problem()
        tools = self.tools(key, revision, selection)
        intent = route(question)
        if selection is None and intent != "abstain":
            tools, intent = direct_tools(tools, question, intent)
        session = Session(tools, question)
        engine = "rules"
        fallback = None
        if self.model and self.model.ready and needs_planning(intent, question):
            spans, fallback = await self.try_model(session)
            if not fallback:
                engine = "model"
        if fallback:
            # Never let a rejected plan influence the offline evidence pool.
            session = Session(tools, question)
        if engine == "rules":
            spans = self.run_local(session, intent)
        if spans and tools.sel is None:
            spans = unbound_evidence(session, spans)
        if spans and (
            intent == "search" or (intent in {"first", "previous"} and needs_explanation(question))
        ):
            spans = select_evidence(
                session, spans, model=engine == "model", direct=selection is None
            )
        if spans and engine == "model":
            if intent == "chain":
                spans = chain_evidence(session, spans)
            elif intent == "relations":
                spans = relation_evidence(session, spans)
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

    async def try_model(self, session):
        """Queue wait, all decisions and final selection share one deadline."""
        try:
            async with asyncio.timeout(REQUEST_SECONDS):
                return await self.run_model(session), None
        except Rejected as exc:
            fallback = str(exc)
        except (TimeoutError, httpx.TimeoutException):
            fallback = "timeout"
        except httpx.HTTPError:
            fallback = "unavailable"
        except (ValueError, KeyError, IndexError, TypeError):
            fallback = "invalid_response"
        scope = session.tools.prefix.scope
        self.store.meta(scope.book_id, scope.revision)
        LOG.warning("Agent switched to local tools (%s)", fallback)
        session.tools.calls.append("fallback")
        return None, fallback

    async def run_profile(self, tools, task):
        scope = tools.prefix.scope

        async def prepare():
            # Workers, including a timed-out model follow-up, must never mutate
            # the QA index or a later fallback session's retrieval state.
            prefix = replace(tools.prefix, _bm25=BM25Index())
            local = ReadingTools(prefix, tools.sel, tools.get_links, tools.calls.copy())
            session = ProfileSession(local, task)
            await asyncio.to_thread(session.prepare)
            self.store.meta(scope.book_id, scope.revision)
            return session

        session = await prepare()
        card, fallback = None, None
        if task.allow_model and self.model and self.model.ready and session.spans:
            card, fallback = await self.try_model(session)
            if fallback:
                tools.calls = session.tools.calls.copy()
                session = await prepare()
        engine = "model" if card is not None else "rules"
        if card is None:
            if session.aliases and session.remaining:
                await asyncio.to_thread(session.follow, Action(tool="search", **session.aliases[0]))
            card = session.materialize(session.local_selection())
        self.store.meta(scope.book_id, scope.revision)
        return {
            **scope.fields(),
            **card,
            "intent": "profile",
            "engine": engine,
            "tools": session.tools.calls,
            "steps": session.trace(),
            "fallback": fallback,
        }

    async def run_model(self, session):
        scope = session.tools.prefix.scope
        calls = session.tools.calls
        if isinstance(session, ProfileSession):
            if session.aliases and session.remaining:
                if hasattr(self.model, "plan"):
                    calls.append("plan")
                    raw = await self.model.plan(session.payload())
                    self.store.meta(scope.book_id, scope.revision)
                    action = Action.model_validate(raw)
                else:
                    action = Action(tool="search", **session.aliases[0])
                await asyncio.to_thread(session.follow, action)
                self.store.meta(scope.book_id, scope.revision)
            calls.append("select")
            raw = await self.model.choose(session.payload())
            self.store.meta(scope.book_id, scope.revision)
            return session.materialize(ProfileSelection.model_validate(raw))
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
                if session.repeats_root_search(action):
                    break
                session.execute(action)
        else:
            # Selection-only adapters use one bounded search.
            session.execute(Action(tool="search"), single=True)
        if not session.spans:
            return []
        calls.append("select")
        payload, groups = session.selection_payload()
        raw = await self.model.choose(payload)
        self.store.meta(scope.book_id, scope.revision)
        result = Answer.model_validate(raw)
        ids = [item.id for item in result.items]
        if (result.status == "EVIDENCE") != bool(ids):
            raise Rejected("invalid_selection")
        return session.select_model(ids, groups)

    def run_local(self, session, intent):
        if intent == "abstain":
            return []
        if intent == "chain":
            return trace_relations(session)
        if intent == "search" and comparison(session.question):
            return lookup_comparison(session)
        step = session.execute(Action(tool=intent), single=True, relation_question=session.question)
        if intent == "search":
            return list(session.spans.values())
        return session.select(step["ids"][:3])
