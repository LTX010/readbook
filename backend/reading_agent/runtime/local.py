"""Deterministic offline policy and relation traversal."""

from ... import handoff
from ...comparison import comparison, lookup_comparison
from ...joins import secondary_clue
from ..contracts import Action
from ..evidence.verify import chain_evidence
from ..tasks.question import followup, needs_third_lookup
from ..tools.relations import partners


def trace_relations(session):
    if session.handoff:
        return handoff.trace(session, session.handoff)
    left, tool, right = followup(session.question)
    first = session.execute(Action(tool="relations"), relation_question=left)
    tried = {session.tools.term}
    for partner, source in partners(first):
        if not session.remaining:
            break
        if partner in tried:
            continue
        tried.add(partner)
        step = session.execute(
            Action(tool=tool, source=source, term=partner), relation_question=right
        )
        if tool == "search" and needs_third_lookup(right):
            for eid in step["ids"]:
                clue = secondary_clue(right, partner, session.quote(eid))
                if session.remaining and clue and clue not in tried:
                    tried.add(clue)
                    session.execute(Action(tool="search", source=eid, term=clue))
                    break
        path = chain_evidence(session, session.spans.values())
        if path:
            return path
    return []


def run_local(session, intent):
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
