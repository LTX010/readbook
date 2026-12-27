"""Deterministic offline policy and relation traversal."""

import re

from ..contracts import Action
from ..evidence.checks import handoff
from ..evidence.checks.comparison import CLOCK, TIME, comparison, time_sources
from ..evidence.checks.joins import secondary_clue
from ..evidence.verify import chain_evidence
from ..guardrails.budget import MAX_CITATIONS
from ..tasks.question import followup, needs_third_lookup
from ..tools.relations import partners


def trace_handoff(session, task):
    if task.verb and task.item and task.giver == session.tools.term:
        # Query the relation index with the first clause only. The recipient
        # must still be identifiable in the returned, literal passage.
        first_clause = re.split("[，,？?]", session.question, 1)[0]
        session.execute(Action(tool="relations"), relation_question=first_clause)
    else:
        session.execute(Action(tool="search"))
    origin = handoff.transfer_origin(session, task)
    if not origin or not session.remaining:
        return []
    source, person, _, _ = origin
    # A search anchored on the recipient has already used this tool and term.
    if person != session.tools.term:
        session.execute(Action(tool="search", source=source, term=person))
    return handoff.evidence(session, task, session.spans.values())


def lookup_comparison(session):
    """Allow one follow-up anchored in a previously retrieved quote."""
    step = session.execute(Action(tool="search"))
    term = session.tools.term
    sources = time_sources(session.question)
    if not sources or not session.remaining:
        return list(session.spans.values())
    left, source, event = sources
    for eid in step["ids"]:
        quote = session.quote(eid)
        if term not in quote:
            continue
        clock = CLOCK.search(quote)
        if clock and clock[0] != term and not TIME.search(quote):
            clue = clock[0]
        elif event and TIME.search(quote) and (left in quote or source in quote):
            clue = next(
                (
                    event[i : i + 2]
                    for i in range(len(event) - 1)
                    if event[i : i + 2] != term and event[i : i + 2] in quote
                ),
                None,
            )
        else:
            continue
        if clue:
            session.execute(Action(tool="search", source=eid, term=clue))
            break
    return list(session.spans.values())


def trace_relations(session):
    if session.handoff:
        return trace_handoff(session, session.handoff)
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
    return session.select(step["ids"][:MAX_CITATIONS])
