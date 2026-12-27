"""Stable evidence IDs, deduplication and explicit group selection."""

from ..contracts import EvidenceSpan, Rejected
from ..guardrails.budget import MAX_CITATIONS


class EvidencePool:
    def __init__(self):
        self.spans: dict[str, EvidenceSpan] = {}
        self.chars = 0

    def register_evidence(self, spans, *, cursor, count, budget):
        ids = {}
        known = {span: eid for eid, span in self.spans.items()}
        for a, b in spans:
            if not 0 <= a < b <= cursor:
                raise Rejected("invalid_action")
            if (a, b) not in known:
                if not count or b - a > budget:
                    continue
                eid = f"E{len(self.spans) + 1}"
                self.spans[eid] = (a, b)
                known[a, b] = eid
                self.chars += b - a
                budget -= b - a
                count -= 1
            ids[a, b] = known[a, b]
        return ids

    def select(self, ids):
        if (
            len(ids) > MAX_CITATIONS
            or len(ids) != len(set(ids))
            or not set(ids) <= self.spans.keys()
        ):
            raise Rejected("invalid_selection")
        return [self.spans[eid] for eid in ids]
