"""Collect bounded, sourced relationship lookups from the current prefix."""

from ..evidence.checks.relations import matches_transfer, relation_filter, transferred
from ..guardrails.budget import MAX_QUOTES
from ..memory.extract import literal_links
from .events import transfer_events


def lookup_relations(tools, *, predicate=None, incoming=None, question="", with_bounds=False):
    tools.calls.append("relations")
    spans = tools.search("")
    if question and predicate:
        # Middle chapters may be outside the first/last mention window.
        spans = sorted(set(spans + tools.search(question)))
    rows = (
        tools.get_links(tools.prefix.scope, tools.term, predicate=predicate, incoming=incoming)
        if tools.get_links is not None
        else ()
    )
    bounds = {row[:5]: row[5] for row in rows}
    literal = [
        edge
        for edge in literal_links(tools.prefix.text, spans, tools.term)
        if (predicate is None or edge[1] == predicate)
        and (incoming is None or (edge[2] == tools.term) == incoming)
    ]
    links = sorted(set(bounds).union(literal), key=lambda v: (-v[4], v[0], v[1], v[2]))
    item = transferred(question)
    if predicate == "GIVE" or (predicate is None and item):
        # The model can follow an observed edge even if the question names
        # the wrong item. Prefer matches but keep other leads for review.
        others = links if predicate is None else []
        if predicate is None:
            _, incoming = relation_filter(tools.term, question)
        links = [
            link
            for link in links
            if link[1] == "GIVE"
            and (incoming is None or (link[2] == tools.term) == incoming)
            and matches_transfer(question, tools.prefix.text[link[3] : link[4]], link[0], link[2])
        ]
        if not links and item and item not in {"它", "他", "她"}:
            # A common speaker or a repeated question may have filled the
            # ranked window. Probe actual co-occurrences, newest first.
            for edge in transfer_events(tools.prefix, tools.term, item, incoming):
                sub, _, obj, a, b = edge
                if matches_transfer(question, tools.prefix.text[a:b], sub, obj):
                    links.append(edge)
                    if len(links) == MAX_QUOTES:
                        break
        links.extend(link for link in others if link not in links)
    return [
        {
            "subject": s,
            "predicate": p,
            "object": o,
            "start": a,
            "end": b,
            **({"max_input_end": bounds.get((s, p, o, a, b), b)} if with_bounds else {}),
        }
        for s, p, o, a, b in links[:MAX_QUOTES]
        if 0 <= a < b <= tools.prefix.scope.cursor
    ]
