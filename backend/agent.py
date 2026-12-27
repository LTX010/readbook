"""One bounded, stateless reading-agent run per request.

Policy selects read-only tools. All outputs are materialized from the authorized
prefix, never from a planner's free-form text.
"""

import asyncio
import logging
import os

import httpx

from .comparison import comparison, lookup_comparison
from .evidence import needs_explanation, plot_candidates, select_evidence
from .evidence_review import initial_lookup, review
from .inference import Action, Answer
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
            item = transferred(question)
            if not links and item and item not in {"它", "他", "她"}:
                # A common speaker or a repeated question may have filled the
                # ranked window. Probe actual co-occurrences, newest first.
                clues = (self.term, item)
                text = self.prefix.text
                candidates = self.prefix.matching_passages(clues, clues)
                for edge in literal_links(text, candidates, self.term):
                    sub, verb, obj, a, b = edge
                    if verb != "GIVE" or (incoming is not None and (obj == self.term) != incoming):
                        continue
                    if matches_transfer(question, text[a:b], sub, obj):
                        links.append(edge)
                        if len(links) == 8:
                            break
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
        self.reflection = os.getenv("ENABLE_EVIDENCE_REFLECTION") != "0"
        self.model = model

    def tools(self, key, revision, selection):
        return ReadingTools(self.store.visible(key, revision), selection, self.store.relations)

    async def run(self, key, revision, selection, question):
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
            try:
                # Queue wait, all decisions and final selection share one deadline.
                async with asyncio.timeout(REQUEST_SECONDS):
                    spans = await self.run_model(session, intent)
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
            **({"reflection": session.reflection} if session.reflection else {}),
        )

    def check_pool(self, session, intent, *, local=False):
        """None leaves other question types on their original verification path."""
        if not self.reflection or not (
            (intent == "chain" and session.handoff)
            or (intent == "search" and comparison(session.question))
        ):
            return None
        if local:
            initial_lookup(session)
        ids = review(session)
        scope = session.tools.prefix.scope
        self.store.meta(scope.book_id, scope.revision)
        return ids

    async def run_model(self, session, intent):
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
                if session.repeats_root_search(action):
                    break
                session.execute(action)
        else:
            # Selection-only adapters use one bounded search.
            session.execute(Action(tool="search"), single=True)
        if not session.spans:
            return []
        proof = self.check_pool(session, intent)
        if proof == []:
            return []
        payload, groups = session.selection_payload(proof)
        spans, ids = await self._select_once(session, payload, groups, proof)
        if not proof or spans:
            return spans
        if not ids:
            session.record("stop", "abstained")
            return []
        # select_model already checked all IDs, duplicates and group expansions.
        # Only a valid partial choice may be reconsidered. A pre-selection
        # search already spent this request's one repair.
        missing = [eid for eid in proof if eid not in ids]
        if (
            session.reflection
            or not set(ids).issubset(proof)
            or getattr(self.model, "allow_reselection", False) is not True
        ):
            session.record("stop", "incomplete_selection", missing)
            return []
        session.record("reselect", "incomplete_selection", missing)
        retry = {**payload, "review": {"reason": "incomplete_selection", "ids": missing}}
        spans, ids = await self._select_once(session, retry, groups, proof)
        if not spans:
            session.record("stop", "incomplete_selection" if ids else "abstained")
        return spans

    async def _select_once(self, session, payload, groups, proof):
        scope = session.tools.prefix.scope
        session.tools.calls.append("select")
        raw = await self.model.choose(payload)
        self.store.meta(scope.book_id, scope.revision)
        result = Answer.model_validate(raw)
        ids = [item.id for item in result.items]
        if (result.status == "EVIDENCE") != bool(ids):
            raise Rejected("invalid_selection")
        return session.select_model(ids, groups, required=proof), ids

    def run_local(self, session, intent):
        proof = self.check_pool(session, intent, local=True)
        if proof is not None:
            return session.select(proof)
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
