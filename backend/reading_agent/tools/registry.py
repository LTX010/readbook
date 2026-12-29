"""Dispatch validated tool actions. Only the caller may decide to finish."""

from ..contracts import Rejected
from ..evidence.checks.joint import prioritize_group
from ..evidence.checks.relations import relation_filter
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES, SearchWindow
from .events import event_edges

READ_TOOLS = ("search", "person", "relations", "memory")


def lookup(
    target,
    name,
    *,
    question,
    relation_question,
    single,
    plain,
    window: SearchWindow,
    for_model=False,
    query_terms=(),
    search_events=None,
):
    edges = []
    if for_model and name == "search":
        # Always consult the text index. An event proof may add literal sources
        # but a miss (or a different verbal form) cannot veto the text hits.
        hits = target.search(
            question, window.lookup_slots, window.lookup_chars, query_terms=query_terms
        )
        if not target.term:
            return hits, edges
        # A session pins both the question and prefix. Rewriting a query cannot
        # change the event proof, so do not rescan frequent names on every step.
        if search_events is None:
            search_events = {}
        if target.term not in search_events:
            search_events[target.term] = event_edges(
                target, question, indexed=False, for_model=True
            )
        events = search_events[target.term]
        if events is None:
            return hits, edges
        records = [(edge["start"], edge["end"]) for edge in events]
        # Preserve the first result from each text ranking when merging event sources.
        keep = 2 if query_terms else 1
        return list(dict.fromkeys(hits[:keep] + records + hits[keep:])), events
    if name in {"memory", "search"} and target.term:
        result = event_edges(target, question, indexed=name == "memory", for_model=for_model)
        if result is not None:
            return [(e["start"], e["end"]) for e in result], result
    if plain and name == "search":
        hits = target.search(question, MAX_QUOTES, MAX_CHARS)
        spans = prioritize_group(target.term, question, target.prefix.text, hits)
    elif name == "search":
        # A follow-up often rediscovers its source. Allow for known passages
        # while retrieving, then charge only new IDs against the budget below.
        spans = target.search(question, window.lookup_slots, window.lookup_chars)
    elif name == "person":
        spans = target.person(window.lookup_slots)
    elif name == "memory":
        edges = target.memory()
        spans = [(e["start"], e["end"]) for e in edges]
    elif name == "relations":
        predicate, incoming = relation_filter(target.term, relation_question)
        edges = target.relations(
            with_bounds=True,
            predicate=predicate,
            incoming=incoming,
            question=relation_question,
        )
        spans = [(e["start"], e["end"]) for e in edges]
    elif name in {"first", "previous"}:
        hit = target.mentions()[name]
        span = target.context(hit["start"], hit["end"], complete=not single) if hit else None
        spans = [span] if span else []
    else:
        raise Rejected("invalid_action")
    return spans, edges
