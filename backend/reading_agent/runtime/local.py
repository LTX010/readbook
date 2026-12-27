"""Deterministic offline policy and relation traversal."""

import re

from ..contracts import Action, Span
from ..evidence.checks import claims, direct, handoff, numeric, ownership, reasoning, roles
from ..evidence.checks.comparison import CLOCK, TIME, comparison, time_sources
from ..evidence.checks.joins import secondary_clue
from ..evidence.checks.relations import partners
from ..evidence.checks.role_chain import review_occupations
from ..evidence.coverage import review_candidates
from ..evidence.verify import chain_evidence
from ..guardrails.budget import MAX_CITATIONS
from .recall import followup_action, linked_search
from .reflection import search_enabled


def trace_handoff(session, task):
    if task.verb and task.item and task.giver == session.tools.term:
        # Query the relation index with the first clause only. The recipient
        # must still be identifiable in the returned, literal passage.
        first_clause = re.split("[，,？?]", session.question, 1)[0]
        session.execute(Action(tool="relations"), relation_question=first_clause)
    else:
        session.execute(Action(tool="search"))
    if session.v2:
        if not session.spans and name_is_new(session, session.tools.term):
            session.execute(Action(tool="search"))
        matches = list(handoff.origins(session, task))
        origin = matches[0] if len(matches) == 1 else None
    else:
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
    if session.v2:
        review = review_candidates(session)
        if review.code in {"ready", "conflict"} or not search_enabled():
            return list(session.spans.values())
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
            if session.v2:
                if review.code != "missing_fact" and not clock:
                    continue
                if review.source_ids and eid not in review.source_ids:
                    continue
                session.replans += 1
                session.record_review("coverage", review, action="search", eligible=True)
            session.execute(Action(tool="search", source=eid, term=clue))
            break
    return list(session.spans.values())


def trace_relations(session):
    if session.handoff:
        return trace_handoff(session, session.handoff)
    left, tool, right = session.followup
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
        if tool == "search" and session.requires_third:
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


def _local_candidates(session, intent):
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


def name_is_new(session, term):
    return session.remaining and ("search", term, None) not in session.seen


def review_anchor(question):
    """These questions name a speaker or role owner, not the transfer endpoint."""
    q = direct.clean(question)
    owner, request = direct.role_query(q)
    if request:
        return owner
    if (
        direct.ASK_ITEM.fullmatch(q)
        or direct.HANDOVER.match(q)
        or direct.EXCHANGE.fullmatch(q)
        and q != question.rstrip("？?")
        or review_occupations(q, {}) is not None
    ):
        return direct.topic(q)
    if task := handoff.passive_request(q):
        return task.giver
    if comparison(q) and re.search("首次|第一次|末次|最后一次", q) and (sources := time_sources(q)):
        return sources[0]
    if numeric.is_bid_question(q):
        _, lot = numeric.bid_parties("", q)
        return lot or None
    if m := claims.DURATION.fullmatch(q):
        return m[1] or m[2]
    if m := reasoning.TRANSFER_REPORT.fullmatch(q):
        return m[1]
    if item := ownership.parse(q):
        return item.speaker or item.subject
    return None


def bind_anchor(tools, anchor):
    if anchor and 0 < len(anchor) <= 24:
        start = tools.prefix.text.rfind(anchor)
        if start >= 0:
            return tools.focus(Span(start, start + len(anchor)))
    return tools


def trace_role(session, owner, request):
    session.execute(Action(tool="search"))
    while session.remaining:
        quotes = {span: session.quote(i) for i, span in session.spans.items()}
        chain = roles.chain(request, owner, quotes)
        if not chain:
            break
        path, endpoint, missing = chain
        if not path or not name_is_new(session, endpoint):
            break
        if not missing and request.verb == "identity":
            break
        source = next(i for i, s in session.spans.items() if s == path[-1])
        session.execute(Action(tool="search", source=source, term=endpoint))


def run_local(session, intent):
    if not session.v2 or intent == "abstain":
        return _local_candidates(session, intent)
    q = direct.clean(session.question)
    owner, request = direct.role_query(q)
    if request:
        trace_role(session, owner, request)
        spans = []
    elif intent == "search" and linked_search(q) and not comparison(q):
        session.execute(Action(tool="search"))
        while session.remaining and (action := followup_action(session)):
            session.execute(action)
        spans = list(session.spans.values())
    else:
        spans = _local_candidates(session, intent)
    review = session.coverage = review_candidates(session)
    session.record_review("coverage", review)
    if review.code == "not_applicable":
        return spans
    if review.code != "ready":
        return []
    return session.select(review.groups[0].required_ids, limit=len(session.spans))
