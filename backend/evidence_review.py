"""Check a bounded evidence pool before selection. Never synthesize a citation."""

from . import comparison, handoff
from .evidence import statements
from .inference import Action


def initial_lookup(session):
    """Preserve the offline custody check when an item search finds both quotes."""
    if not session.handoff:
        session.execute(Action(tool="search"))
        return
    handoff.begin(session, session.handoff)
    if handoff.evidence(session, session.handoff, session.spans.values()):
        handoff.trace_recipient(session, session.handoff)


def _inspect(session):
    """Return the verified path, a missing fact or stop reason, and a sourced lookup."""
    if session.handoff:
        return handoff.assess(session, session.handoff)

    term, question = session.tools.term, session.question
    sentences = [
        (span, line)
        for eid, span in sorted(session.spans.items(), key=lambda item: item[1])
        for line in statements(session.quote(eid))
    ]
    path = comparison.compare_times(term, question, sentences, unique=True)
    if path is None:
        return [], "conflicting_times", None
    if path:
        return path, "complete", None
    # A more specific joint verifier may already have established the two
    # records (e.g. first or last event). Keep its selection obligations.
    groups = session.payload()["joint_candidates"]
    if len(groups) == 1:
        return [session.spans[eid] for eid in groups[0]], "complete", None
    action = comparison.followup(session, session.spans)
    return [], "missing_time_source", action


def review(session):
    """Try at most one grounded search. The caller still verifies the final selection."""
    path, reason, action = _inspect(session)
    if action:
        source = [action.source]
        if not session.remaining:
            session.record("stop", "budget", source)
            return []
        if session.searched(action.term):
            session.record("stop", "duplicate", source)
            return []
        session.record("search", reason, source)
        previous = len(session.spans)
        session.execute(action)
        if len(session.spans) == previous:
            session.record("stop", "no_new_evidence", source)
            return []
        path, reason, _ = _inspect(session)
    if not path:
        session.record("stop", reason)
        return []
    by_span = {span: eid for eid, span in session.spans.items()}
    return [by_span[span] for span in sorted(path)]
