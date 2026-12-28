"""Read-only review of all registered passages before any V2 citation decision."""

from ..contracts import EvidenceGroup, ReviewResult
from ..guardrails.budget import MAX_CITATIONS
from ..memory.proof import review as review_events
from .checks import comparison, grounding, handoff, inscription, numbered, numeric, reasoning
from .checks.direct import review_direct
from .checks.discourse import Proof
from .checks.joint import narrative_answer
from .checks.role_chain import review_occupations
from .checks.support import covers_questions, creator_reply, question_parts, statements


def _numeric_path(term, question, quotes, text):
    if check := numeric.minimum_check(question):
        paths = [
            span
            for span, quote in quotes.items()
            if term in quote
            for line in statements(quote)
            if check(line)
        ]
        return paths if len(paths) == 1 else []
    for resolver in (numeric.bid_answer, numeric.measurement_answer):
        # The lookup helper also prioritizes related passages. Only the
        # observed pool is authoritative for final attribution and conflicts.
        result = resolver(term, question, quotes, text, review=True)
        if result is not None:
            return result
    return None


def _path(session, quotes):
    question, term = session.question, session.tools.term
    events = review_events(session)
    if events is not None:
        return events
    text = session.tools.prefix.text
    occupations = review_occupations(question, quotes)
    if occupations is not None:
        return occupations
    numbered_evidence = numbered.assess(question, term, quotes)
    if numbered_evidence is not None:
        return numbered_evidence
    task = session.handoff or handoff.passive_request(question)
    if task:
        return handoff.assess(session, task)
    if handoff.unresolved_destination(question):
        return ReviewResult("unverified")
    path = review_direct(session, quotes)
    if path is not None:
        return path
    parts = question_parts(question)
    if len(parts) > 1:
        # An amount or a threshold can match a substring of the question.
        # Require an independent proof for every requested reading.
        paths = [_numeric_path(term, part, quotes, text) for part in parts]
        if any(path is not None for path in paths):
            return sorted({span for path in paths for span in path}) if all(paths) else []
    elif (path := _numeric_path(term, question, quotes, text)) is not None:
        return path
    proof = reasoning.assess(question, quotes, text)
    if proof is not None:
        return proof
    if comparison.comparison(question):
        if len(parts) > 1:
            return ReviewResult("unverified")
        lines = [(s, line) for s, q in sorted(quotes.items()) for line in statements(q)]
        return comparison.assess(term, question, lines, {s: i for i, s in session.spans.items()})
    if len(parts) == 1:
        reply = creator_reply(term, question, quotes, text)
        if reply is not None:
            return reply
    explicit = grounding.explicit_relation(question)
    if explicit:
        matches = [span for span, line in quotes.items() if explicit[1](line)]
        return matches if len(matches) == 1 else []
    path = grounding.bundle(term, question, quotes, text)
    if path is not None:
        return path
    # Let joint requests (e.g. a container's markings and contents) bind
    # all their fields first. A single inscription still needs its source.
    path = inscription.assess(session.cleaned_question, quotes, text)
    if path is not None:
        return path
    # Unknown questions still use the B verifier. A recognized partial
    # question must never be mistaken for an unrecognized one.
    path = narrative_answer(term, question, quotes, text)
    if path is not None and len(path) > 1:
        return path
    return None


def review_candidates(session):
    """Only a complete proof can define a selectable group."""
    if any(step.get("outcome") == "conflict" for step in session.observations):
        return ReviewResult("conflict")
    # No memory hit is inconclusive. A grounded lookup is still permitted if
    # the model requests one, without weakening checks on eventual candidates.
    if (
        not session.spans
        and session.observations
        and session.observations[-1]["tool"] == "memory"
        and session.observations[-1].get("outcome") in {"miss", "not_ready", "not_applicable"}
    ):
        return ReviewResult("not_applicable")
    if not session.within_scope(session.spans.values(), session.tools.prefix.scope.cursor):
        return ReviewResult("unverified")
    by_span = {span: eid for eid, span in session.spans.items()}
    quotes = {span: session.quote(eid) for span, eid in by_span.items()}
    proof = _path(session, quotes)
    if isinstance(proof, ReviewResult):
        return proof
    if proof is None:
        if not covers_questions(session, quotes.values()):
            return ReviewResult("unverified")
        return ReviewResult("not_applicable")
    if not isinstance(proof, Proof):
        proof = Proof(tuple(proof))
    if not proof.citations or len(proof.citations) > MAX_CITATIONS:
        return ReviewResult("unverified")
    if not set(proof.required) <= quotes.keys():
        return ReviewResult("unverified")
    term = session.tools.term
    if term and not any(term in quotes[span] for span in proof.required):
        return ReviewResult("unverified")
    required = tuple(by_span[s] for s in proof.required)
    display = tuple(by_span[s] for s in sorted(set(proof.citations)))
    group = EvidenceGroup(required, tuple(i for i in required if i not in display), display)
    return ReviewResult("ready", groups=(group,))


def verify_group(session, spans):
    """Recheck full coverage and explicit membership before projecting display spans."""
    review = review_candidates(session)
    if review.code != "ready":
        return []
    for group in review.groups:
        required = [session.spans[i] for i in group.required_ids]
        if len(spans) == len(required) and set(spans) == set(required):
            return [session.spans[i] for i in group.display_ids]
    return []
