"""Stable evidence IDs, deduplication and explicit group selection."""

from ..contracts import Rejected
from ..guardrails.budget import MAX_CITATIONS


class EvidencePool:
    def __init__(self):
        self.spans: dict[str, tuple[int, int]] = {}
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

    def select_model(self, ids, groups):
        # Only an explicit group ID authorizes expansion. Apply the normal
        # limit and duplicate checks to the underlying quotations as well.
        expanded = [eid for item in ids for eid in groups.get(item, (item,))]
        spans = self.select(expanded)
        selected = set(expanded)
        for group in groups.values():
            if selected.intersection(group) and not selected.issuperset(group):
                return []
        return spans

    def select(self, ids):
        if (
            len(ids) > MAX_CITATIONS
            or len(ids) != len(set(ids))
            or not set(ids) <= self.spans.keys()
        ):
            raise Rejected("invalid_selection")
        return [self.spans[eid] for eid in ids]
