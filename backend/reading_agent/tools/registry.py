"""Dispatch validated tool actions. Only the caller may decide to finish."""

from ..contracts import Rejected
from ..evidence.checks.joint import prioritize_group
from ..evidence.checks.relations import relation_filter
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES, SearchWindow
from ..memory.proof import enabled as memory_enabled
from .events import event_edges

READ_TOOLS = {
    "search": "按问题和可选短词检索已读原句，可无锚点。词面命中不保证回答正确。",
    "person": "按锚点原词找人物提及及附近原句，同名不一定是同一人。",
    "relations": "按锚点查关联双方及有出处的关系，注意方向和实际行动人。",
    "memory": "按锚点查已索引的事件、别名和出处。索引未就绪或未命中不代表正文中没有。",
    "first": "返回锚点原词在已读范围内首次出现所在的完整原句，不能证明事件先后。",
    "previous": "返回锚点原词在本次定位之前最近一次出现所在的完整原句，不能证明最近一次事件。",
}


def enabled_tools():
    """Feature settings are independent of the question and of index contents."""
    return tuple(t for t in READ_TOOLS if t != "memory" or memory_enabled())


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
    if for_model and name not in enabled_tools():
        raise Rejected("tool_unavailable")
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
