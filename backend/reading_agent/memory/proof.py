"""Read event candidates and verify their dependencies without supplying a selection."""

import os
from dataclasses import dataclass

from .events import CURRENT, InvalidEvent, recall, request, visible_records


@dataclass(frozen=True)
class Proof:
    outcome: str
    events: tuple = ()

    @property
    def spans(self):
        return [(e.start, e.end) for e in self.events]


def enabled():
    return os.getenv("ENABLE_EVENT_MEMORY", "1") == "1"


def resolve(tools, question, *, indexed, for_model=False):
    """Incomplete coverage cannot establish the last event in a book."""
    query = request(question, tools.term)
    if query is None or not query.term:
        return Proof("not_applicable")
    # The reader may highlight only part of an item name. When checking an
    # answer, keep the full object and direction specified in the question.
    if query.term != tools.term and (indexed or not query.by_item):
        return Proof("not_applicable")
    prefix = tools.prefix
    if indexed:
        if not enabled() or not tools.events:
            return Proof("not_applicable")
        if not tools.indexed(prefix.scope):
            return Proof("not_ready")
    reader = tools.events if indexed else visible_records
    candidates = set() if for_model else None
    try:
        result = recall(reader, prefix, query, candidates=candidates)
    except InvalidEvent:
        return Proof("error")
    if result is None:
        return Proof("not_applicable")
    if not result:
        # Absence is distinct from an observed but inconsistent assignment.
        if candidates is not None:
            return Proof("conflict", tuple(sorted(candidates))) if candidates else Proof("miss")
        found = any(True for _ in reader(prefix, query.term))
        return Proof("conflict" if found else "miss")
    return Proof("hit", tuple(sorted(result)))


def review(session):
    """Apply the same veto when the model used search alone. Never add unselected quotes."""
    if CURRENT.fullmatch(session.question.strip().rstrip("？?")):
        return []
    result = session.event_proof
    if result is None or result.outcome in {"not_ready", "not_applicable"}:
        result = resolve(session.tools, session.question, indexed=False)
    if result.outcome == "not_applicable":
        return None
    return result.spans
