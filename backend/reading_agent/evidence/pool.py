"""Stable evidence IDs, deduplication and explicit group selection."""

from ..contracts import Evidence, EvidenceSpan, Rejected
from ..guardrails.budget import MAX_CITATIONS
from ..language import label


class EvidencePool:
    def __init__(self):
        self.spans: dict[str, EvidenceSpan] = {}
        self.evidence: dict[str, Evidence] = {}
        self.chars = 0

    def register_evidence(self, spans, *, cursor, count, budget, action=None, edges=(), text=None):
        limits = {}
        for edge in edges:
            span = (edge["start"], edge["end"])
            limits[span] = max(limits.get(span, 0), edge["max_input_end"])
        ids = {}
        known = {span: eid for eid, span in self.spans.items()}
        for a, b in spans:
            limit = limits.get((a, b), b)
            if not 0 <= a < b <= limit <= cursor:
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
            eid = known[a, b]
            kind = label(text[a:b]) if text is not None else "QUOTE"
            item = self.evidence.setdefault(eid, Evidence(a, b, limit, kind))
            item.max_input_end = max(item.max_input_end, limit)
            if action:
                item.tools.add(action.tool)
                if action.source and action.source != eid:
                    item.sources.add(action.source)
            ids[a, b] = eid
        # An old ID can be rediscovered via a longer input. Propagate that
        # bound to descendants, including cycles, without allocating new IDs.
        for _ in range(len(self.evidence)):
            changed = False
            for item in self.evidence.values():
                for source in item.sources:
                    if item.max_input_end < self.evidence[source].max_input_end:
                        item.max_input_end = self.evidence[source].max_input_end
                        changed = True
            if not changed:
                break
        return ids

    def within_scope(self, spans, cursor):
        """Recheck the full inherited input bound before rendering an answer."""
        allowed = {
            (item.start, item.end)
            for item in self.evidence.values()
            if 0 <= item.start < item.end <= item.max_input_end <= cursor
        }
        return all(span in allowed for span in spans)

    def select(self, ids):
        if (
            len(ids) > MAX_CITATIONS
            or len(ids) != len(set(ids))
            or not set(ids) <= self.spans.keys()
        ):
            raise Rejected("invalid_selection")
        return [self.spans[eid] for eid in ids]
