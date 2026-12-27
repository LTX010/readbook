"""Dispatch validated tool actions. Only the caller may decide to finish."""

from ..contracts import Rejected
from ..evidence.checks.joint import prioritize_group
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES, SearchWindow
from .relations import relation_filter


def lookup(target, name, *, question, relation_question, single, plain, window: SearchWindow):
    edges = []
    if plain and name == "search":
        hits = target.search(question, MAX_QUOTES, MAX_CHARS)
        spans = prioritize_group(target.term, question, target.prefix.text, hits)
    elif name == "search":
        # A follow-up often rediscovers its source. Allow for known passages
        # while retrieving, then charge only new IDs against the budget below.
        spans = target.search(question, window.lookup_slots, window.lookup_chars)
    elif name == "relations":
        predicate, incoming = relation_filter(target.term, relation_question)
        edges = target.relations(
            prioritize=single,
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
